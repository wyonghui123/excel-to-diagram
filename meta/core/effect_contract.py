# -*- coding: utf-8 -*-
"""通用 Effect 执行协议纯契约 owner（L23 B0 / spec §3–§5）。

边界：
  · 只持有 Effect 执行协议对象（ExecutionRef/EffectPlan/EffectReceipt/
    CompensationPlan/Capability）、规范化摘要、幂等/资源键与失败语义判定；
  · 不读写 DB、不建运行时表、不实现业务效果；执行事实仍归属既有账本
    （package_deployments/seed_deployments/feature_flag_* 等）；
  · effect_kind 词表不另定义，只引用 change_control_contract.CHANGE_TYPES；
  · 错误码 owner：仅本模块的 EFFECT_*（CHANGE_* / ROLLOUT_* 等仍归各自 owner）。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Mapping, Optional, Protocol, Tuple

from meta.core.change_control_contract import (
    CHANGE_TYPES,
    FORBIDDEN_KEY_TOKENS,
    RISK_LEVELS,
)

EFFECT_CONTRACT_OWNER = 'meta/core/effect_contract.py'

#: 错误码（spec §3.3 owner；EFFECT_*）
EFFECT_KIND_UNSUPPORTED = 'EFFECT_KIND_UNSUPPORTED'
EFFECT_REF_REQUIRED = 'EFFECT_REF_REQUIRED'
EFFECT_REF_UNRESOLVED = 'EFFECT_REF_UNRESOLVED'
EFFECT_REF_DIGEST_MISMATCH = 'EFFECT_REF_DIGEST_MISMATCH'
EFFECT_REF_TENANT_MISMATCH = 'EFFECT_REF_TENANT_MISMATCH'
EFFECT_IRREVERSIBLE_UNSUPPORTED = 'EFFECT_IRREVERSIBLE_UNSUPPORTED'
EFFECT_STATUS_UNKNOWN = 'EFFECT_STATUS_UNKNOWN'
EFFECT_RECONCILE_REQUIRED = 'EFFECT_RECONCILE_REQUIRED'
EFFECT_LEASE_CONFLICT = 'EFFECT_LEASE_CONFLICT'
EFFECT_COMPENSATION_UNAVAILABLE = 'EFFECT_COMPENSATION_UNAVAILABLE'
EFFECT_INVALID = 'EFFECT_INVALID'
EFFECT_ERROR_CODES: Tuple[str, ...] = (
    EFFECT_KIND_UNSUPPORTED,
    EFFECT_REF_REQUIRED,
    EFFECT_REF_UNRESOLVED,
    EFFECT_REF_DIGEST_MISMATCH,
    EFFECT_REF_TENANT_MISMATCH,
    EFFECT_IRREVERSIBLE_UNSUPPORTED,
    EFFECT_STATUS_UNKNOWN,
    EFFECT_RECONCILE_REQUIRED,
    EFFECT_LEASE_CONFLICT,
    EFFECT_COMPENSATION_UNAVAILABLE,
    EFFECT_INVALID,
)

#: 解析器类型白名单（引用如何解析到已固化内容；不存 payload）
RESOLVER_TYPES: Tuple[str, ...] = (
    'package_registry',
    'seed_manifest_batch',
    'flag_snapshot',
    'config_baseline',
    'migration_declaration',
    'release_artifact',
)

#: ExecutionRef.metadata_json 白名单键（只允许标量摘要，禁止行/payload/密钥）
EFFECT_METADATA_KEYS: Tuple[str, ...] = (
    'trigger_batch_id',
    'flag_name',
    'manifest_sha256',
    'row_count',
    'snapshot_id',
    'package_code',
    'package_version',
    'component_key',
    'entity_type',
    'ring_code',
    'rollout_plan_id',
    # [L23 B 2026-12-21] 解析内容摘要（服务端 resolver 复核，不存内容）
    'content_sha256',
)

#: ExecutionRef 字段白名单
EXECUTION_REF_FIELDS: Tuple[str, ...] = (
    'ref_code',
    'effect_kind',
    'tenant_id',
    'env',
    'resource_key',
    'resolver_type',
    'resolver_ref',
    'content_digest',
    'plan_hash',
    'schema_version',
    'snapshot_ref',
    'metadata_json',
)

#: Capability 字段
CAPABILITY_FIELDS: Tuple[str, ...] = (
    'kind',
    'contract_version',
    'reversible',
    'compensatable',
    'snapshot_required',
    'supports_verify',
    'supports_reconcile',
    'supports_canary',
    'requires_approval_action',
    'compensation_action',
    'blast_radius',
    'retry_classes',
)
BLAST_RADII: Tuple[str, ...] = (
    'single_target', 'ring', 'tenant', 'multi_tenant')
RETRY_CLASSES: Tuple[str, ...] = (
    'idempotent_retry', 'reconcile_first', 'no_retry')

#: EffectReceipt 状态（协议对象，不是持久化 step/change 状态机）
RECEIPT_STATUSES: Tuple[str, ...] = (
    'applied',
    'verified',
    'failed',
    'unknown',
    'compensated',
    'compensation_failed',
    'restored',
    'restore_required',
)

#: 补偿/恢复模式（spec §3.1 / §4.2）
COMPENSATION_MODES: Tuple[str, ...] = ('compensate', 'rollback', 'restore')

#: EffectPlan 字段白名单
PLAN_FIELDS: Tuple[str, ...] = (
    'plan_hash',
    'effect_kind',
    'target',
    'preconditions',
    'actions_summary',
    'risk_level',
    'requires_approval',
    'reversible',
    'compensatable',
    'policy_version',
)

#: EffectReceipt 字段白名单
RECEIPT_FIELDS: Tuple[str, ...] = (
    'receipt_id',
    'execution_ref',
    'step_ref',
    'status',
    'ledger_ref',
    'evidence_uri',
    'error_code',
    'started_at',
    'finished_at',
    'attempt',
    'idempotency_key',
)

#: CompensationPlan 字段白名单
COMPENSATION_PLAN_FIELDS: Tuple[str, ...] = (
    'parent_change_id',
    'target_receipt_ref',
    'baseline_snapshot_ref',
    'mode',
    'preconditions',
    'irreversible_ack',
)

_ENV_RE = re.compile(r'^[a-z][a-z0-9_]{0,15}$')
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_REF_CODE_RE = re.compile(r'^ER-[a-z][a-z0-9_]{0,15}-[0-9a-f]{16}$')
_VERSION_RE = re.compile(r'^\d+(\.\d+){0,2}$')
_CODE_RE = re.compile(r'^[A-Z][A-Z0-9_]{1,63}$')


class EffectContractError(ValueError):
    """Effect 执行协议契约错误（携带稳定 owner 错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> EffectContractError:
    return EffectContractError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _assert_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(EFFECT_INVALID, '%s 必须为布尔值' % field)
    return value


def _assert_no_forbidden_keys(value: Any, path: str = 'effect') -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if any(token in lowered for token in FORBIDDEN_KEY_TOKENS):
                raise _fail(
                    EFFECT_INVALID,
                    '%s 禁止包含敏感/载荷键: %s' % (path, key_text))
            _assert_no_forbidden_keys(item, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_forbidden_keys(item, '%s[%d]' % (path, index))
    elif isinstance(value, (bytes, bytearray)):
        raise _fail(EFFECT_INVALID, '%s 禁止二进制/载荷值' % path)


def canonical_json(value: Any) -> str:
    """规范化 JSON（键排序/紧凑分隔/UTF-8），用于稳定摘要。"""
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False,
        separators=(',', ':'), default=str)


def compute_content_digest(value: Any) -> str:
    """规范化内容 sha256 摘要（64 位小写十六进制）。"""
    return hashlib.sha256(canonical_json(value).encode('utf-8')).hexdigest()


def supported_effect_kinds() -> Tuple[str, ...]:
    """返回可治理效果类型（只读引用 CHANGE_TYPES，不另定义词表）。"""
    return tuple(CHANGE_TYPES)


def validate_effect_kind(effect_kind: Any) -> str:
    """校验 effect_kind（唯一真源 change_control_contract.CHANGE_TYPES）。"""
    kind = _text(effect_kind)
    if kind not in CHANGE_TYPES:
        raise _fail(
            EFFECT_KIND_UNSUPPORTED,
            'effect_kind 非法或未注册: %r（合法: %s）'
            % (effect_kind, '/'.join(CHANGE_TYPES)))
    return kind


def validate_resolver_type(resolver_type: Any) -> str:
    value = _text(resolver_type)
    if value not in RESOLVER_TYPES:
        raise _fail(
            EFFECT_INVALID,
            'resolver_type 非法: %r（合法: %s）'
            % (resolver_type, '/'.join(RESOLVER_TYPES)))
    return value


def validate_metadata(metadata: Any) -> Dict[str, Any]:
    """校验 ExecutionRef.metadata_json（白名单键 + 标量值）。"""
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise _fail(EFFECT_INVALID, 'metadata_json 必须为对象')
    _assert_no_forbidden_keys(metadata, 'metadata_json')
    unknown = set(metadata) - set(EFFECT_METADATA_KEYS)
    if unknown:
        raise _fail(
            EFFECT_INVALID,
            'metadata_json 含非白名单键: %s' % sorted(unknown))
    normalized: Dict[str, Any] = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, bool):
            normalized[str(key)] = value
        elif isinstance(value, int):
            if value < 0:
                raise _fail(
                    EFFECT_INVALID, 'metadata_json.%s 不能为负数' % key)
            normalized[str(key)] = value
        elif isinstance(value, float):
            normalized[str(key)] = value
        elif isinstance(value, str):
            if len(value) > 256:
                raise _fail(
                    EFFECT_INVALID,
                    'metadata_json.%s 超过 256 字符' % key)
            normalized[str(key)] = value
        else:
            raise _fail(
                EFFECT_INVALID,
                'metadata_json.%s 只允许标量值' % key)
    return normalized


def _ref_digest_basis(
    *,
    effect_kind: str,
    tenant_id: int,
    env: str,
    resource_key: str,
    resolver_type: str,
    resolver_ref: str,
    schema_version: str,
    snapshot_ref: Optional[str],
    metadata: Mapping[str, Any],
) -> Dict[str, Any]:
    return {
        'effect_kind': effect_kind,
        'tenant_id': tenant_id,
        'env': env,
        'resource_key': resource_key,
        'resolver_type': resolver_type,
        'resolver_ref': resolver_ref,
        'schema_version': schema_version,
        'snapshot_ref': snapshot_ref or '',
        'metadata_json': dict(metadata),
    }


def _validate_sha256(value: Any, field: str) -> str:
    text = _text(value).lower()
    if not _SHA256_RE.match(text):
        raise _fail(
            EFFECT_INVALID, '%s 必须为 64 位十六进制 sha256' % field)
    return text


def build_execution_ref(
    effect_kind: Any,
    resource_key: Any,
    resolver_type: Any,
    resolver_ref: Any,
    *,
    tenant_id: Any,
    env: Any,
    schema_version: Any = '1.0',
    snapshot_ref: Any = None,
    plan_hash: Any = None,
    metadata: Any = None,
) -> Dict[str, Any]:
    """构建不可变 ExecutionRef（确定性 ref_code/content_digest）。"""
    kind = validate_effect_kind(effect_kind)
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(EFFECT_INVALID, 'tenant_id 必须为非负整数')
    env_text = _text(env).lower()
    if not _ENV_RE.match(env_text):
        raise _fail(EFFECT_INVALID, 'env 非法: %r' % (env,))
    res_key = _text(resource_key)
    if not res_key or len(res_key) > 128:
        raise _fail(EFFECT_INVALID, 'resource_key 必须为非空且不超过 128 字符')
    r_type = validate_resolver_type(resolver_type)
    r_ref = _text(resolver_ref)
    if not r_ref or len(r_ref) > 256:
        raise _fail(EFFECT_INVALID, 'resolver_ref 必须为非空且不超过 256 字符')
    version = _text(schema_version or '1.0')
    if not _VERSION_RE.match(version):
        raise _fail(EFFECT_INVALID, 'schema_version 非法: %r' % (schema_version,))
    snap = _text(snapshot_ref) or None
    if snap is not None and len(snap) > 256:
        raise _fail(EFFECT_INVALID, 'snapshot_ref 超过 256 字符')
    plan_hash_text = None
    if plan_hash is not None and _text(plan_hash):
        plan_hash_text = _validate_sha256(plan_hash, 'plan_hash')
    meta = validate_metadata(metadata)
    basis = _ref_digest_basis(
        effect_kind=kind, tenant_id=tenant_id, env=env_text,
        resource_key=res_key, resolver_type=r_type, resolver_ref=r_ref,
        schema_version=version, snapshot_ref=snap, metadata=meta)
    digest = compute_content_digest(basis)
    return {
        'ref_code': 'ER-%s-%s' % (env_text, digest[:16]),
        'effect_kind': kind,
        'tenant_id': tenant_id,
        'env': env_text,
        'resource_key': res_key,
        'resolver_type': r_type,
        'resolver_ref': r_ref,
        'content_digest': digest,
        'plan_hash': plan_hash_text,
        'schema_version': version,
        'snapshot_ref': snap,
        'metadata_json': meta,
    }


def validate_execution_ref(
    ref: Any,
    *,
    expected_tenant_id: Optional[int] = None,
    expected_env: Optional[str] = None,
) -> Dict[str, Any]:
    """校验 ExecutionRef 不可变性与租户/环境绑定（失败 fail-closed）。"""
    if ref is None:
        raise _fail(EFFECT_REF_REQUIRED, '缺少 execution_ref')
    if not isinstance(ref, Mapping):
        raise _fail(EFFECT_INVALID, 'execution_ref 必须为对象')
    _assert_no_forbidden_keys(ref, 'execution_ref')
    unknown = set(ref) - set(EXECUTION_REF_FIELDS)
    if unknown:
        raise _fail(
            EFFECT_INVALID,
            'execution_ref 含非白名单键: %s' % sorted(unknown))
    for field in (
            'ref_code', 'effect_kind', 'tenant_id', 'env', 'resource_key',
            'resolver_type', 'resolver_ref', 'content_digest',
            'schema_version', 'metadata_json'):
        if field not in ref:
            raise _fail(EFFECT_REF_REQUIRED, 'execution_ref 缺少字段: %s' % field)
    kind = validate_effect_kind(ref.get('effect_kind'))
    tenant_id = ref.get('tenant_id')
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(EFFECT_INVALID, 'execution_ref.tenant_id 必须为非负整数')
    env_text = _text(ref.get('env')).lower()
    if not _ENV_RE.match(env_text):
        raise _fail(EFFECT_INVALID, 'execution_ref.env 非法: %r' % (ref.get('env'),))
    res_key = _text(ref.get('resource_key'))
    if not res_key or len(res_key) > 128:
        raise _fail(EFFECT_INVALID, 'execution_ref.resource_key 非法')
    r_type = validate_resolver_type(ref.get('resolver_type'))
    r_ref = _text(ref.get('resolver_ref'))
    if not r_ref or len(r_ref) > 256:
        raise _fail(EFFECT_INVALID, 'execution_ref.resolver_ref 非法')
    version = _text(ref.get('schema_version'))
    if not _VERSION_RE.match(version):
        raise _fail(EFFECT_INVALID, 'execution_ref.schema_version 非法')
    snap_raw = ref.get('snapshot_ref')
    snap = _text(snap_raw) or None
    if snap is not None and len(snap) > 256:
        raise _fail(EFFECT_INVALID, 'execution_ref.snapshot_ref 超过 256 字符')
    meta = validate_metadata(ref.get('metadata_json'))
    digest = _validate_sha256(ref.get('content_digest'), 'content_digest')
    basis = _ref_digest_basis(
        effect_kind=kind, tenant_id=tenant_id, env=env_text,
        resource_key=res_key, resolver_type=r_type, resolver_ref=r_ref,
        schema_version=version, snapshot_ref=snap, metadata=meta)
    expected_digest = compute_content_digest(basis)
    if digest != expected_digest:
        raise _fail(
            EFFECT_REF_DIGEST_MISMATCH,
            'execution_ref.content_digest 与引用内容不一致')
    ref_code = _text(ref.get('ref_code'))
    if not _REF_CODE_RE.match(ref_code) \
            or not ref_code.endswith(digest[:16]):
        raise _fail(
            EFFECT_REF_DIGEST_MISMATCH,
            'execution_ref.ref_code 与 content_digest 不一致')
    plan_hash = None
    if ref.get('plan_hash') is not None and _text(ref.get('plan_hash')):
        plan_hash = _validate_sha256(ref.get('plan_hash'), 'plan_hash')
    if expected_tenant_id is not None and tenant_id != expected_tenant_id:
        raise _fail(
            EFFECT_REF_TENANT_MISMATCH,
            'execution_ref.tenant_id=%s 与目标租户=%s 不一致'
            % (tenant_id, expected_tenant_id))
    if expected_env is not None \
            and env_text != _text(expected_env).lower():
        raise _fail(
            EFFECT_REF_TENANT_MISMATCH,
            'execution_ref.env=%s 与目标环境=%s 不一致'
            % (env_text, expected_env))
    return {
        'ref_code': ref_code,
        'effect_kind': kind,
        'tenant_id': tenant_id,
        'env': env_text,
        'resource_key': res_key,
        'resolver_type': r_type,
        'resolver_ref': r_ref,
        'content_digest': digest,
        'plan_hash': plan_hash,
        'schema_version': version,
        'snapshot_ref': snap,
        'metadata_json': meta,
    }


def verify_resolved_digest(ref: Mapping[str, Any], resolved_content: Any) -> str:
    """校验 resolver 解析内容摘要与 ExecutionRef.content_digest 一致。"""
    expected = _text(ref.get('content_digest')).lower()
    if not _SHA256_RE.match(expected):
        raise _fail(EFFECT_REF_REQUIRED, 'execution_ref 缺少合法 content_digest')
    actual = (resolved_content if isinstance(resolved_content, str)
              and _SHA256_RE.match(resolved_content.strip().lower())
              else compute_content_digest(resolved_content))
    actual = actual.strip().lower()
    if actual != expected:
        raise _fail(
            EFFECT_REF_DIGEST_MISMATCH,
            '解析内容摘要 %s 与 execution_ref.content_digest 不一致'
            % actual[:12])
    return actual


def validate_capability(capability: Any) -> Dict[str, Any]:
    """校验 adapter 能力声明（CapabilityDescriptor）。"""
    if not isinstance(capability, Mapping):
        raise _fail(EFFECT_INVALID, 'capability 必须为对象')
    unknown = set(capability) - set(CAPABILITY_FIELDS)
    if unknown:
        raise _fail(
            EFFECT_INVALID,
            'capability 含非白名单键: %s' % sorted(unknown))
    kind = validate_effect_kind(capability.get('kind'))
    version = _text(capability.get('contract_version'))
    if not _VERSION_RE.match(version):
        raise _fail(
            EFFECT_INVALID, 'contract_version 非法: %r'
            % (capability.get('contract_version'),))
    normalized: Dict[str, Any] = {
        'kind': kind,
        'contract_version': version,
        'reversible': _assert_bool(
            capability.get('reversible', False), 'reversible'),
        'compensatable': _assert_bool(
            capability.get('compensatable', False), 'compensatable'),
        'snapshot_required': _assert_bool(
            capability.get('snapshot_required', False), 'snapshot_required'),
        'supports_verify': _assert_bool(
            capability.get('supports_verify', False), 'supports_verify'),
        'supports_reconcile': _assert_bool(
            capability.get('supports_reconcile', False),
            'supports_reconcile'),
        'supports_canary': _assert_bool(
            capability.get('supports_canary', False), 'supports_canary'),
    }
    for field in ('requires_approval_action', 'compensation_action'):
        raw = capability.get(field)
        if raw is not None and _text(raw):
            value = _text(raw)
            if len(value) > 64:
                raise _fail(EFFECT_INVALID, '%s 超过 64 字符' % field)
            normalized[field] = value
        else:
            normalized[field] = None
    blast = _text(capability.get('blast_radius') or 'single_target')
    if blast not in BLAST_RADII:
        raise _fail(EFFECT_INVALID, 'blast_radius 非法: %r' % blast)
    normalized['blast_radius'] = blast
    retries_raw = capability.get('retry_classes') or ('reconcile_first',)
    if not isinstance(retries_raw, (list, tuple)):
        raise _fail(EFFECT_INVALID, 'retry_classes 必须为列表')
    retries = []
    for item in retries_raw:
        value = _text(item)
        if value not in RETRY_CLASSES:
            raise _fail(EFFECT_INVALID, 'retry_class 非法: %r' % item)
        retries.append(value)
    normalized['retry_classes'] = tuple(retries)
    return normalized


def validate_plan(plan: Any) -> Dict[str, Any]:
    """校验 EffectPlan（adapter plan() 输出的白名单摘要）。"""
    if not isinstance(plan, Mapping):
        raise _fail(EFFECT_INVALID, 'effect plan 必须为对象')
    _assert_no_forbidden_keys(plan, 'effect_plan')
    unknown = set(plan) - set(PLAN_FIELDS)
    if unknown:
        raise _fail(
            EFFECT_INVALID,
            'effect plan 含非白名单键: %s' % sorted(unknown))
    plan_hash = _validate_sha256(plan.get('plan_hash'), 'plan_hash')
    kind = validate_effect_kind(plan.get('effect_kind'))
    target = plan.get('target')
    if not isinstance(target, Mapping):
        raise _fail(EFFECT_INVALID, 'effect plan target 必须为对象')
    tenant_id = target.get('tenant_id')
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(EFFECT_INVALID, 'effect plan target.tenant_id 非法')
    env_text = _text(target.get('env')).lower()
    if not _ENV_RE.match(env_text):
        raise _fail(EFFECT_INVALID, 'effect plan target.env 非法')
    risk = _text(plan.get('risk_level') or 'low').lower()
    if risk not in RISK_LEVELS:
        raise _fail(EFFECT_INVALID, 'effect plan risk_level 非法: %r' % risk)
    actions_raw = plan.get('actions_summary')
    if not isinstance(actions_raw, (list, tuple)):
        raise _fail(EFFECT_INVALID, 'actions_summary 必须为列表')
    actions = []
    for item in actions_raw:
        text = _text(item)
        if not text or len(text) > 200:
            raise _fail(
                EFFECT_INVALID, 'actions_summary 项必须为非空且不超过 200 字符')
        actions.append(text)
    preconditions_raw = plan.get('preconditions') or ()
    if not isinstance(preconditions_raw, (list, tuple)):
        raise _fail(EFFECT_INVALID, 'preconditions 必须为列表')
    preconditions = []
    for item in preconditions_raw:
        text = _text(item)
        if not text or len(text) > 200:
            raise _fail(
                EFFECT_INVALID, 'preconditions 项必须为非空且不超过 200 字符')
        preconditions.append(text)
    policy_version = _text(plan.get('policy_version')) or None
    if policy_version is not None and len(policy_version) > 64:
        raise _fail(EFFECT_INVALID, 'policy_version 超过 64 字符')
    return {
        'plan_hash': plan_hash,
        'effect_kind': kind,
        'target': {
            'tenant_id': tenant_id,
            'env': env_text,
            'ring_code': _text(target.get('ring_code')) or None,
        },
        'preconditions': tuple(preconditions),
        'actions_summary': tuple(actions),
        'risk_level': risk,
        'requires_approval': _assert_bool(
            plan.get('requires_approval', False), 'requires_approval'),
        'reversible': _assert_bool(
            plan.get('reversible', False), 'reversible'),
        'compensatable': _assert_bool(
            plan.get('compensatable', False), 'compensatable'),
        'policy_version': policy_version,
    }


def validate_receipt(receipt: Any) -> Dict[str, Any]:
    """校验 EffectReceipt（只做关联/恢复索引，事实仍归既有账本）。"""
    if not isinstance(receipt, Mapping):
        raise _fail(EFFECT_INVALID, 'effect receipt 必须为对象')
    _assert_no_forbidden_keys(receipt, 'effect_receipt')
    unknown = set(receipt) - set(RECEIPT_FIELDS)
    if unknown:
        raise _fail(
            EFFECT_INVALID,
            'effect receipt 含非白名单键: %s' % sorted(unknown))
    for field in ('receipt_id', 'execution_ref', 'status'):
        if not _text(receipt.get(field)):
            raise _fail(EFFECT_REF_REQUIRED, 'effect receipt 缺少字段: %s' % field)
    receipt_id = _text(receipt.get('receipt_id'))
    if len(receipt_id) > 128:
        raise _fail(EFFECT_INVALID, 'receipt_id 超过 128 字符')
    status = _text(receipt.get('status'))
    if status not in RECEIPT_STATUSES:
        raise _fail(
            EFFECT_INVALID,
            'effect receipt status 非法: %r（合法: %s）'
            % (status, '/'.join(RECEIPT_STATUSES)))
    attempt = receipt.get('attempt', 0)
    if isinstance(attempt, bool) or not isinstance(attempt, int) \
            or attempt < 0:
        raise _fail(EFFECT_INVALID, 'attempt 必须为非负整数')
    normalized: Dict[str, Any] = {
        'receipt_id': receipt_id,
        'execution_ref': _text(receipt.get('execution_ref')),
        'step_ref': _text(receipt.get('step_ref')) or None,
        'status': status,
        'ledger_ref': _text(receipt.get('ledger_ref')) or None,
        'evidence_uri': _text(receipt.get('evidence_uri')) or None,
        'error_code': _text(receipt.get('error_code')) or None,
        'started_at': _text(receipt.get('started_at')) or None,
        'finished_at': _text(receipt.get('finished_at')) or None,
        'attempt': attempt,
        'idempotency_key': _text(receipt.get('idempotency_key')) or None,
    }
    error_code = normalized['error_code']
    if error_code is not None and not _CODE_RE.match(error_code):
        raise _fail(EFFECT_INVALID, 'error_code 格式非法: %r' % error_code)
    idem = normalized['idempotency_key']
    if idem is not None:
        normalized['idempotency_key'] = _validate_sha256(
            idem, 'idempotency_key')
    return normalized


def validate_compensation_plan(plan: Any) -> Dict[str, Any]:
    """校验 CompensationPlan / RestorePlan（不可逆必须显式确认）。"""
    if not isinstance(plan, Mapping):
        raise _fail(EFFECT_INVALID, 'compensation plan 必须为对象')
    _assert_no_forbidden_keys(plan, 'compensation_plan')
    unknown = set(plan) - set(COMPENSATION_PLAN_FIELDS)
    if unknown:
        raise _fail(
            EFFECT_INVALID,
            'compensation plan 含非白名单键: %s' % sorted(unknown))
    parent = plan.get('parent_change_id')
    if parent is None or isinstance(parent, bool):
        raise _fail(EFFECT_INVALID, 'parent_change_id 不能为空')
    if isinstance(parent, int):
        if parent < 0:
            raise _fail(EFFECT_INVALID, 'parent_change_id 必须为非负整数')
        parent_text: Any = parent
    else:
        parent_text = _text(parent)
        if not parent_text:
            raise _fail(EFFECT_INVALID, 'parent_change_id 不能为空')
    target_receipt = _text(plan.get('target_receipt_ref'))
    if not target_receipt:
        raise _fail(EFFECT_REF_REQUIRED, 'target_receipt_ref 不能为空')
    mode = _text(plan.get('mode'))
    if mode not in COMPENSATION_MODES:
        raise _fail(
            EFFECT_INVALID,
            'compensation mode 非法: %r（合法: %s）'
            % (mode, '/'.join(COMPENSATION_MODES)))
    snapshot = _text(plan.get('baseline_snapshot_ref')) or None
    if mode == 'restore' and not snapshot:
        raise _fail(
            EFFECT_REF_REQUIRED, 'restore 模式必须提供 baseline_snapshot_ref')
    irreversible_ack = _assert_bool(
        plan.get('irreversible_ack', False), 'irreversible_ack')
    preconditions_raw = plan.get('preconditions') or ()
    if not isinstance(preconditions_raw, (list, tuple)):
        raise _fail(EFFECT_INVALID, 'preconditions 必须为列表')
    preconditions = []
    for item in preconditions_raw:
        text = _text(item)
        if not text or len(text) > 200:
            raise _fail(
                EFFECT_INVALID, 'preconditions 项必须为非空且不超过 200 字符')
        preconditions.append(text)
    return {
        'parent_change_id': parent_text,
        'target_receipt_ref': target_receipt,
        'baseline_snapshot_ref': snapshot,
        'mode': mode,
        'preconditions': tuple(preconditions),
        'irreversible_ack': irreversible_ack,
    }


def resolve_failure_action(
    *,
    applied: bool,
    unknown: bool = False,
    capability: Optional[Mapping[str, Any]] = None,
    has_snapshot: bool = False,
    auto_rollback: bool = True,
) -> Dict[str, Any]:
    """按 spec §4.2 判定失败后的动作（rollback/compensate/restore/reconcile）。"""
    _assert_bool(applied, 'applied')
    _assert_bool(unknown, 'unknown')
    _assert_bool(has_snapshot, 'has_snapshot')
    _assert_bool(auto_rollback, 'auto_rollback')
    if unknown:
        return {
            'action': 'reconcile',
            'automatic': True,
            'requires_human': False,
            'reason_code': EFFECT_STATUS_UNKNOWN,
        }
    if not applied:
        return {
            'action': 'rollback',
            'automatic': auto_rollback,
            'requires_human': not auto_rollback,
            'reason_code': None,
        }
    if capability is None:
        raise _fail(EFFECT_KIND_UNSUPPORTED, '缺少 adapter capability')
    cap = validate_capability(capability)
    if cap['compensatable']:
        return {
            'action': 'compensate',
            'automatic': auto_rollback,
            'requires_human': not auto_rollback,
            'reason_code': None,
        }
    if has_snapshot:
        return {
            'action': 'restore',
            'automatic': False,
            'requires_human': True,
            'reason_code': EFFECT_COMPENSATION_UNAVAILABLE,
        }
    return {
        'action': 'fail_closed',
        'automatic': False,
        'requires_human': True,
        'reason_code': EFFECT_IRREVERSIBLE_UNSUPPORTED,
    }


def effect_idempotency_key(
    change_id: Any,
    target_id: Any,
    step_id: Any,
    plan_hash: Any,
    adapter: Any,
    adapter_version: Any,
) -> str:
    """执行层幂等键：hash(change_id,target_id,step_id,plan_hash,adapter,version)。"""
    basis = {
        'change_id': _text(change_id),
        'target_id': _text(target_id),
        'step_id': _text(step_id),
        'plan_hash': _validate_sha256(plan_hash, 'plan_hash'),
        'adapter': _text(adapter),
        'adapter_version': _text(adapter_version),
    }
    if not basis['change_id'] or not basis['adapter'] \
            or not basis['adapter_version']:
        raise _fail(
            EFFECT_INVALID,
            'change_id/adapter/adapter_version 不能为空')
    return compute_content_digest(basis)


def effect_resource_key(
    *,
    tenant_id: Any,
    env: Any,
    effect_kind: Any,
    target_identity: Any,
) -> str:
    """effect 资源租约键（tenant/env/kind/target identity 的稳定摘要）。"""
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(EFFECT_INVALID, 'tenant_id 必须为非负整数')
    env_text = _text(env).lower()
    if not _ENV_RE.match(env_text):
        raise _fail(EFFECT_INVALID, 'env 非法: %r' % (env,))
    kind = validate_effect_kind(effect_kind)
    target = _text(target_identity)
    if not target:
        raise _fail(EFFECT_INVALID, 'target_identity 不能为空')
    basis = {
        'tenant_id': tenant_id,
        'env': env_text,
        'effect_kind': kind,
        'target_identity': target[:128],
    }
    return 'rk:%s' % compute_content_digest(basis)


class EffectAdapter(Protocol):
    """效果适配器协议（实现归属现有 domain owner）。"""

    kind: str
    contract_version: str

    def capability(self) -> Mapping[str, Any]:
        ...

    def resolve(self, ref: Mapping[str, Any],
                context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def plan(self, intent: Mapping[str, Any], resolved: Mapping[str, Any],
             context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def validate(self, plan: Mapping[str, Any],
                 context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def apply(self, plan: Mapping[str, Any],
              context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def verify(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
               context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def compensate(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                   context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def restore(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                snapshot_ref: str,
                context: Mapping[str, Any]) -> Mapping[str, Any]:
        ...

    def reconcile(self, execution_ref: Mapping[str, Any],
                  context: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        ...


__all__ = [
    'EFFECT_CONTRACT_OWNER',
    'EFFECT_KIND_UNSUPPORTED',
    'EFFECT_REF_REQUIRED',
    'EFFECT_REF_UNRESOLVED',
    'EFFECT_REF_DIGEST_MISMATCH',
    'EFFECT_REF_TENANT_MISMATCH',
    'EFFECT_IRREVERSIBLE_UNSUPPORTED',
    'EFFECT_STATUS_UNKNOWN',
    'EFFECT_RECONCILE_REQUIRED',
    'EFFECT_LEASE_CONFLICT',
    'EFFECT_COMPENSATION_UNAVAILABLE',
    'EFFECT_INVALID',
    'EFFECT_ERROR_CODES',
    'RESOLVER_TYPES',
    'EFFECT_METADATA_KEYS',
    'EXECUTION_REF_FIELDS',
    'CAPABILITY_FIELDS',
    'RECEIPT_STATUSES',
    'COMPENSATION_MODES',
    'EffectContractError',
    'canonical_json',
    'compute_content_digest',
    'supported_effect_kinds',
    'validate_effect_kind',
    'validate_resolver_type',
    'validate_metadata',
    'build_execution_ref',
    'validate_execution_ref',
    'verify_resolved_digest',
    'validate_capability',
    'validate_plan',
    'validate_receipt',
    'validate_compensation_plan',
    'resolve_failure_action',
    'effect_idempotency_key',
    'effect_resource_key',
    'EffectAdapter',
]
