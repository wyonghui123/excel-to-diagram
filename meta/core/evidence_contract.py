# -*- coding: utf-8 -*-
"""治理证据事件（EvidenceEvent）纯契约 owner（L23 B0 / spec §3.1、G7）。

边界：
  · 只校验结构化白名单事件（引用/摘要/结果），不存 payload、行内容、prompt、
    密钥；不读写 DB，不建第二审计账本；
  · 摘要算法复用 effect_contract.compute_content_digest，不另定义第二套；
  · 证据事件落库/导出由既有审计/OTel/备份设施消费。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Mapping, Tuple

from meta.core.change_control_contract import FORBIDDEN_KEY_TOKENS
from meta.core.effect_contract import compute_content_digest

EVIDENCE_CONTRACT_OWNER = 'meta/core/evidence_contract.py'

#: 主体类型白名单（与 change_control_contract.REQUESTER_TYPES 对齐并含 system）
EVIDENCE_ACTOR_TYPES: Tuple[str, ...] = ('user', 'agent', 'service', 'system')

#: 结果词表
EVIDENCE_OUTCOMES: Tuple[str, ...] = (
    'allowed', 'denied', 'succeeded', 'failed', 'skipped', 'unknown')

#: EvidenceEvent 字段白名单
EVIDENCE_EVENT_FIELDS: Tuple[str, ...] = (
    'event_id',
    'event_type',
    'occurred_at',
    'tenant_id',
    'env',
    'change_id',
    'execution_ref',
    'step_ref',
    'actor',
    'policy_ref',
    'approval_ref',
    'outcome',
    'trace_id',
    'payload_digest',
)

_ACTOR_FIELDS: Tuple[str, ...] = ('actor_type', 'actor_id')
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_EVENT_TYPE_RE = re.compile(r'^[a-z][a-z0-9_]{1,63}$')
_ENV_RE = re.compile(r'^[a-z][a-z0-9_]{0,15}$')
_TRACE_RE = re.compile(r'^[0-9a-f]{16,64}$')


class EvidenceContractError(ValueError):
    """证据事件契约错误（稳定错误码直接复用语义名）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> EvidenceContractError:
    return EvidenceContractError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _assert_no_forbidden_keys(value: Any, path: str = 'evidence') -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if lowered == 'payload_digest':
                # 白名单摘要键（只存摘要不存原文）
                _assert_no_forbidden_keys(item, '%s.%s' % (path, key_text))
                continue
            if any(token in lowered for token in FORBIDDEN_KEY_TOKENS):
                raise _fail(
                    'EVIDENCE_INVALID',
                    '%s 禁止包含敏感/载荷键: %s' % (path, key_text))
            _assert_no_forbidden_keys(item, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_forbidden_keys(item, '%s[%d]' % (path, index))
    elif isinstance(value, (bytes, bytearray)):
        raise _fail('EVIDENCE_INVALID', '%s 禁止二进制/载荷值' % path)


def payload_digest(payload: Any) -> str:
    """计算 payload 的规范化摘要（只存摘要，不存原文）。"""
    return compute_content_digest(payload)


def validate_actor(actor: Any) -> Dict[str, str]:
    if not isinstance(actor, Mapping):
        raise _fail('EVIDENCE_INVALID', 'actor 必须为对象')
    unknown = set(actor) - set(_ACTOR_FIELDS)
    if unknown:
        raise _fail(
            'EVIDENCE_INVALID', 'actor 含非白名单键: %s' % sorted(unknown))
    actor_type = _text(actor.get('actor_type')).lower()
    if actor_type not in EVIDENCE_ACTOR_TYPES:
        raise _fail(
            'EVIDENCE_INVALID',
            'actor_type 非法: %r（合法: %s）'
            % (actor.get('actor_type'), '/'.join(EVIDENCE_ACTOR_TYPES)))
    actor_id = _text(actor.get('actor_id'))
    if not actor_id or len(actor_id) > 128:
        raise _fail(
            'EVIDENCE_INVALID', 'actor_id 必须为非空且不超过 128 字符')
    return {'actor_type': actor_type, 'actor_id': actor_id}


def validate_evidence_event(event: Any) -> Dict[str, Any]:
    """校验 EvidenceEvent（白名单字段；禁止 payload/密钥/原文）。"""
    if not isinstance(event, Mapping):
        raise _fail('EVIDENCE_INVALID', 'evidence event 必须为对象')
    _assert_no_forbidden_keys(event)
    unknown = set(event) - set(EVIDENCE_EVENT_FIELDS)
    if unknown:
        raise _fail(
            'EVIDENCE_INVALID',
            'evidence event 含非白名单键: %s' % sorted(unknown))
    for field in ('event_id', 'event_type', 'occurred_at', 'outcome'):
        if not _text(event.get(field)):
            raise _fail('EVIDENCE_INVALID', 'evidence event 缺少字段: %s' % field)
    event_id = _text(event.get('event_id'))
    if len(event_id) > 128:
        raise _fail('EVIDENCE_INVALID', 'event_id 超过 128 字符')
    event_type = _text(event.get('event_type')).lower()
    if not _EVENT_TYPE_RE.match(event_type):
        raise _fail('EVIDENCE_INVALID', 'event_type 非法: %r' % event_type)
    occurred_at = _text(event.get('occurred_at'))
    if len(occurred_at) > 40:
        raise _fail('EVIDENCE_INVALID', 'occurred_at 超过 40 字符')
    tenant_id = event.get('tenant_id')
    if tenant_id is not None:
        if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
                or tenant_id < 0:
            raise _fail('EVIDENCE_INVALID', 'tenant_id 必须为非负整数')
    env = _text(event.get('env')).lower() or None
    if env is not None and not _ENV_RE.match(env):
        raise _fail('EVIDENCE_INVALID', 'env 非法: %r' % event.get('env'))
    outcome = _text(event.get('outcome')).lower()
    if outcome not in EVIDENCE_OUTCOMES:
        raise _fail(
            'EVIDENCE_INVALID',
            'outcome 非法: %r（合法: %s）'
            % (event.get('outcome'), '/'.join(EVIDENCE_OUTCOMES)))
    actor = validate_actor(event.get('actor'))
    digest_raw = _text(event.get('payload_digest')).lower()
    digest = None
    if digest_raw:
        if not _SHA256_RE.match(digest_raw):
            raise _fail('EVIDENCE_INVALID', 'payload_digest 必须为 64 位十六进制')
        digest = digest_raw
    trace_raw = _text(event.get('trace_id')).lower()
    trace_id = None
    if trace_raw:
        if not _TRACE_RE.match(trace_raw):
            raise _fail('EVIDENCE_INVALID', 'trace_id 非法: %r' % trace_raw)
        trace_id = trace_raw
    normalized: Dict[str, Any] = {
        'event_id': event_id,
        'event_type': event_type,
        'occurred_at': occurred_at,
        'tenant_id': tenant_id,
        'env': env,
        'change_id': _text(event.get('change_id')) or None,
        'execution_ref': _text(event.get('execution_ref')) or None,
        'step_ref': _text(event.get('step_ref')) or None,
        'actor': actor,
        'policy_ref': _text(event.get('policy_ref')) or None,
        'approval_ref': _text(event.get('approval_ref')) or None,
        'outcome': outcome,
        'trace_id': trace_id,
        'payload_digest': digest,
    }
    for field in ('change_id', 'execution_ref', 'step_ref'):
        value = normalized[field]
        if value is not None and len(value) > 128:
            raise _fail('EVIDENCE_INVALID', '%s 超过 128 字符' % field)
    return normalized


__all__ = [
    'EVIDENCE_CONTRACT_OWNER',
    'EVIDENCE_ACTOR_TYPES',
    'EVIDENCE_OUTCOMES',
    'EVIDENCE_EVENT_FIELDS',
    'EvidenceContractError',
    'payload_digest',
    'validate_actor',
    'validate_evidence_event',
]
