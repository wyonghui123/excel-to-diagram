# -*- coding: utf-8 -*-
"""统一变更控制面（Change Control）纯契约 owner。

边界（spec-saas-transport-agent-governance §4.3.1/§4.4.1/§5.4/§17.2）：
  · 只持有 Change 类型/状态词表、状态机合法迁移、创建载荷白名单校验与
    change_code 生成；不读写 DB、不建运行时表/API；
  · 错误码 owner：CHANGE_*（§5.4）；
  · risk_level 词表与白名单摘要形状在本模块唯一定义，approval/policy 契约只引用。
"""
from __future__ import annotations

import re
import secrets
from datetime import date, datetime, timezone
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

CHANGE_CONTROL_OWNER = 'meta/core/change_control_contract.py'

#: 封闭词表：变更类型（§4.3.1）
CHANGE_TYPES: Tuple[str, ...] = (
    'config_package',
    'extension_package',
    'seed',
    'feature_flag',
    'migration',
    'code_release',
    'config_apply',
)

#: 封闭词表：Change 状态（唯一真源，§4.4.1）
CHANGE_STATUSES: Tuple[str, ...] = (
    'draft',
    'submitted',
    'approved',
    'rejected',
    'scheduled',
    'applying',
    'applied',
    'partially_applied',
    'failed',
    'rolled_back',
    'cancelled',
)

#: 终态：不可回退，仅允许新建 change 做补偿/回滚（§4.4.1）
TERMINAL_CHANGE_STATUSES: Tuple[str, ...] = (
    'applied',
    'partially_applied',
    'rejected',
    'cancelled',
    'rolled_back',
    'failed',
)

#: 合法状态迁移（§4.4.1，仅向前）
ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'draft': ('submitted',),
    'submitted': ('approved', 'rejected', 'cancelled'),
    'approved': ('scheduled', 'applying'),
    'scheduled': ('applying', 'cancelled'),
    'applying': (
        'applied', 'partially_applied', 'failed', 'rolled_back', 'cancelled'),
    'applied': (),
    'partially_applied': (),
    'rejected': (),
    'cancelled': (),
    'rolled_back': (),
    'failed': (),
}

#: 变更目标状态（§4.3.2）
TARGET_STATUSES: Tuple[str, ...] = (
    'pending', 'in_progress', 'applied', 'skipped', 'failed',
    'rolled_back', 'cancelled',
)

#: 风险等级封闭词表（§4.3.1，由策略计算，不复制到其他 owner）
RISK_LEVELS: Tuple[str, ...] = ('low', 'medium', 'high', 'critical')

#: 请求主体类型（§4.3.1）
REQUESTER_TYPES: Tuple[str, ...] = ('user', 'agent', 'service')

#: 创建/存储载荷白名单字段（§4.3.1/§5.3）；拒绝任意 payload/密钥键
CHANGE_PAYLOAD_FIELDS: Tuple[str, ...] = (
    'change_type',
    'title',
    'publisher',
    'namespace',
    'package_code',
    'package_version',
    'artifact_sha256',
    'plan_hash',
    'plan_summary',
    'risk_level',
    'tenant_id',
    'env',
    'requested_by',
    'requested_by_type',
    'source_system',
    'external_ref',
    'targets',
    # [L23 B 2026-12-21] 不可变执行引用（由服务层经 meta/core/effect_contract 校验）
    'execution_ref',
    'execution_refs',
    'parent_change_id',
    'compensation_plan',
)

#: 计划摘要 components 项白名单（§4.3.1，禁止行内容）
PLAN_SUMMARY_COMPONENT_FIELDS: Tuple[str, ...] = (
    'kind', 'rows', 'insert', 'update', 'skip', 'preserve',
    'manual_merge', 'revert',
)
PLAN_SUMMARY_NUMERIC_FIELDS: Tuple[str, ...] = (
    'rows', 'insert', 'update', 'skip', 'preserve', 'manual_merge', 'revert',
)

#: 任何层级出现即拒绝的敏感/payload 键片段（大小写不敏感）
FORBIDDEN_KEY_TOKENS: Tuple[str, ...] = (
    'payload', 'secret', 'password', 'passwd', 'token', 'credential',
    'private_key', 'api_key', 'access_key', 'authorization', 'cookie',
)

#: 错误码（§5.4 owner；CHANGE_*）
CHANGE_INVALID = 'CHANGE_INVALID'
CHANGE_INVALID_TRANSITION = 'CHANGE_INVALID_TRANSITION'
CHANGE_PLAN_MISMATCH = 'CHANGE_PLAN_MISMATCH'
CHANGE_REQUIRED = 'CHANGE_REQUIRED'
CHANGE_CONCURRENT_APPLY = 'CHANGE_CONCURRENT_APPLY'
CHANGE_IDEMPOTENCY_CONFLICT = 'CHANGE_IDEMPOTENCY_CONFLICT'
CHANGE_LEDGER_DIVERGENCE = 'CHANGE_LEDGER_DIVERGENCE'
CHANGE_ERROR_CODES: Tuple[str, ...] = (
    CHANGE_INVALID,
    CHANGE_INVALID_TRANSITION,
    CHANGE_PLAN_MISMATCH,
    CHANGE_REQUIRED,
    CHANGE_CONCURRENT_APPLY,
    CHANGE_IDEMPOTENCY_CONFLICT,
    CHANGE_LEDGER_DIVERGENCE,
)

_ENV_RE = re.compile(r'^[a-z][a-z0-9_]{0,15}$')
_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+$')
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_CODE_PREFIX_RE = re.compile(r'^[A-Z][A-Z0-9]{0,7}$')
_RAND_RE = re.compile(r'^[a-z0-9]{6}$')


class ChangeControlError(ValueError):
    """变更控制面契约错误（携带稳定 owner 错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> ChangeControlError:
    return ChangeControlError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _assert_no_forbidden_keys(value: Any, path: str = 'payload') -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if any(token in lowered for token in FORBIDDEN_KEY_TOKENS):
                raise _fail(
                    CHANGE_INVALID,
                    '%s 禁止包含敏感/载荷键: %s' % (path, key_text))
            _assert_no_forbidden_keys(item, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_forbidden_keys(item, '%s[%d]' % (path, index))
    elif isinstance(value, (bytes, bytearray)):
        raise _fail(CHANGE_INVALID, '%s 禁止二进制/载荷值' % path)


def is_terminal(status: Any) -> bool:
    """是否为终态。"""
    return _text(status) in TERMINAL_CHANGE_STATUSES


def validate_transition(current: Any, next_status: Any) -> bool:
    """校验 Change 状态迁移（非法抛 CHANGE_INVALID_TRANSITION）。"""
    cur = _text(current)
    nxt = _text(next_status)
    if cur not in CHANGE_STATUSES:
        raise _fail(CHANGE_INVALID, '当前状态非法: %r' % (current,))
    if nxt not in CHANGE_STATUSES:
        raise _fail(CHANGE_INVALID, '目标状态非法: %r' % (next_status,))
    if nxt not in ALLOWED_TRANSITIONS.get(cur, ()):
        raise _fail(
            CHANGE_INVALID_TRANSITION,
            '非法状态迁移: %s -> %s（合法目标: %s）'
            % (cur, nxt, '/'.join(ALLOWED_TRANSITIONS.get(cur, ())) or '无'))
    return True


def _validate_sha256(value: Any, field: str) -> Optional[str]:
    text = _text(value).lower()
    if not text:
        return None
    if not _SHA256_RE.match(text):
        raise _fail(CHANGE_INVALID, '%s 必须为 64 位十六进制 sha256' % field)
    return text


def _validate_plan_summary(summary: Any) -> Dict[str, Any]:
    _assert_no_forbidden_keys(summary, 'plan_summary')
    if not isinstance(summary, Mapping):
        raise _fail(CHANGE_INVALID, 'plan_summary 必须为对象')
    unknown = set(summary) - {'components', 'totals'}
    if unknown:
        raise _fail(
            CHANGE_INVALID,
            'plan_summary 含非白名单键: %s' % sorted(unknown))
    components_raw = summary.get('components') or ()
    if not isinstance(components_raw, (list, tuple)):
        raise _fail(CHANGE_INVALID, 'plan_summary.components 必须为列表')
    components = []
    for index, item in enumerate(components_raw):
        if not isinstance(item, Mapping):
            raise _fail(
                CHANGE_INVALID,
                'plan_summary.components[%d] 必须为对象' % index)
        unknown_item = set(item) - set(PLAN_SUMMARY_COMPONENT_FIELDS)
        if unknown_item:
            raise _fail(
                CHANGE_INVALID,
                'plan_summary.components[%d] 含非白名单键: %s'
                % (index, sorted(unknown_item)))
        kind = _text(item.get('kind'))
        if not kind:
            raise _fail(
                CHANGE_INVALID,
                'plan_summary.components[%d] 缺少 kind' % index)
        normalized = {'kind': kind}
        for field in PLAN_SUMMARY_NUMERIC_FIELDS:
            raw = item.get(field, 0)
            if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
                raise _fail(
                    CHANGE_INVALID,
                    'plan_summary.components[%d].%s 必须为非负整数'
                    % (index, field))
            normalized[field] = raw
        components.append(normalized)
    totals_raw = summary.get('totals') or {}
    if not isinstance(totals_raw, Mapping):
        raise _fail(CHANGE_INVALID, 'plan_summary.totals 必须为对象')
    totals: Dict[str, int] = {}
    for key, value in totals_raw.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise _fail(
                CHANGE_INVALID,
                'plan_summary.totals.%s 必须为非负整数' % key)
        totals[str(key)] = value
    return {'components': tuple(components), 'totals': totals}


def _validate_targets(targets: Any) -> Tuple[Dict[str, Any], ...]:
    if not isinstance(targets, (list, tuple)) or not targets:
        raise _fail(CHANGE_INVALID, 'targets 必须为非空列表')
    normalized = []
    seen = set()
    for index, item in enumerate(targets):
        if not isinstance(item, Mapping):
            raise _fail(CHANGE_INVALID, 'targets[%d] 必须为对象' % index)
        unknown = set(item) - {'tenant_id', 'env', 'ring_code'}
        if unknown:
            raise _fail(
                CHANGE_INVALID,
                'targets[%d] 含非白名单键: %s' % (index, sorted(unknown)))
        tenant_id = item.get('tenant_id')
        if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
                or tenant_id < 0:
            raise _fail(
                CHANGE_INVALID,
                'targets[%d].tenant_id 必须为非负整数' % index)
        env = _text(item.get('env')).lower()
        if not _ENV_RE.match(env):
            raise _fail(CHANGE_INVALID, 'targets[%d].env 非法' % index)
        key = (tenant_id, env)
        if key in seen:
            raise _fail(CHANGE_INVALID, 'targets 存在重复目标: %r' % (key,))
        seen.add(key)
        ring_code = _text(item.get('ring_code')) or None
        normalized.append({
            'tenant_id': tenant_id,
            'env': env,
            'ring_code': ring_code,
        })
    return tuple(normalized)


def validate_change_payload(data: Any) -> Dict[str, Any]:
    """校验 Change 创建载荷（白名单键/摘要形状；拒绝 payload/密钥键）。"""
    if not isinstance(data, Mapping):
        raise _fail(CHANGE_INVALID, 'change 载荷必须为对象')
    _assert_no_forbidden_keys(data, 'change')
    unknown = set(data) - set(CHANGE_PAYLOAD_FIELDS)
    if unknown:
        raise _fail(
            CHANGE_INVALID,
            'change 载荷含非白名单键: %s' % sorted(unknown))
    change_type = _text(data.get('change_type'))
    if change_type not in CHANGE_TYPES:
        raise _fail(
            CHANGE_INVALID,
            'change_type 非法: %r（合法: %s）'
            % (data.get('change_type'), '/'.join(CHANGE_TYPES)))
    title = _text(data.get('title'))
    if not title or len(title) > 200:
        raise _fail(CHANGE_INVALID, 'title 必须为非空且不超过 200 字符')
    risk_level = _text(data.get('risk_level') or 'low').lower()
    if risk_level not in RISK_LEVELS:
        raise _fail(
            CHANGE_INVALID,
            'risk_level 非法: %r（合法: %s）'
            % (data.get('risk_level'), '/'.join(RISK_LEVELS)))
    tenant_id = data.get('tenant_id')
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(CHANGE_INVALID, 'tenant_id 必须为非负整数')
    env = _text(data.get('env')).lower()
    if not _ENV_RE.match(env):
        raise _fail(CHANGE_INVALID, 'env 非法: %r' % (data.get('env'),))
    requested_by = _text(data.get('requested_by'))
    if not requested_by or len(requested_by) > 64:
        raise _fail(CHANGE_INVALID, 'requested_by 必须为非空且不超过 64 字符')
    requested_by_type = _text(
        data.get('requested_by_type') or 'user').lower()
    if requested_by_type not in REQUESTER_TYPES:
        raise _fail(
            CHANGE_INVALID,
            'requested_by_type 非法: %r（合法: %s）'
            % (data.get('requested_by_type'), '/'.join(REQUESTER_TYPES)))
    package_version = _text(data.get('package_version')) or None
    if package_version is not None and not _VERSION_RE.match(package_version):
        raise _fail(
            CHANGE_INVALID,
            'package_version 必须为 x.y.z: %r' % (package_version,))
    normalized: Dict[str, Any] = {
        'change_type': change_type,
        'title': title,
        'risk_level': risk_level,
        'tenant_id': tenant_id,
        'env': env,
        'requested_by': requested_by,
        'requested_by_type': requested_by_type,
        'publisher': _text(data.get('publisher')) or None,
        'namespace': _text(data.get('namespace')) or None,
        'package_code': _text(data.get('package_code')) or None,
        'package_version': package_version,
        'artifact_sha256': _validate_sha256(
            data.get('artifact_sha256'), 'artifact_sha256'),
        'plan_hash': _validate_sha256(data.get('plan_hash'), 'plan_hash'),
        'source_system': _text(data.get('source_system')) or None,
        'external_ref': _text(data.get('external_ref')) or None,
    }
    plan_summary = data.get('plan_summary')
    if plan_summary is not None:
        normalized['plan_summary'] = _validate_plan_summary(plan_summary)
    targets = data.get('targets')
    if targets is not None:
        normalized['targets'] = _validate_targets(targets)
    # 执行引用/补偿字段只做结构透传，语义校验由服务层 effect_contract 完成
    for ref_field in ('execution_ref', 'execution_refs',
                      'parent_change_id', 'compensation_plan'):
        if ref_field in data and data.get(ref_field) is not None:
            normalized[ref_field] = data.get(ref_field)
    return normalized


def new_change_code(
    env: Any,
    prefix: str = 'CR',
    *,
    now: Any = None,
    rand: Optional[str] = None,
) -> str:
    """生成 change_code：``<PREFIX>-<env>-<yyyyMMdd>-<6位随机>``（≤64）。"""
    env_text = _text(env).lower()
    if not _ENV_RE.match(env_text):
        raise _fail(CHANGE_INVALID, 'env 非法: %r' % (env,))
    prefix_text = _text(prefix).upper()
    if not _CODE_PREFIX_RE.match(prefix_text):
        raise _fail(CHANGE_INVALID, 'prefix 非法: %r' % (prefix,))
    if now is None:
        moment = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        moment = now
    elif isinstance(now, date):
        moment = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    elif isinstance(now, str) and len(now) >= 10:
        try:
            moment = datetime.strptime(now[:10], '%Y-%m-%d')
        except ValueError as exc:
            raise _fail(CHANGE_INVALID, 'now 非法: %r' % (now,)) from exc
    else:
        raise _fail(CHANGE_INVALID, 'now 非法: %r' % (now,))
    suffix = _text(rand).lower() if rand is not None else secrets.token_hex(3)
    if not _RAND_RE.match(suffix):
        raise _fail(CHANGE_INVALID, 'rand 必须为 6 位小写字母/数字')
    code = '%s-%s-%s-%s' % (
        prefix_text, env_text, moment.strftime('%Y%m%d'), suffix)
    if len(code) > 64:
        raise _fail(CHANGE_INVALID, 'change_code 超过 64 字符: %s' % code)
    return code


__all__ = [
    'CHANGE_CONTROL_OWNER',
    'CHANGE_TYPES',
    'CHANGE_STATUSES',
    'TERMINAL_CHANGE_STATUSES',
    'ALLOWED_TRANSITIONS',
    'TARGET_STATUSES',
    'RISK_LEVELS',
    'REQUESTER_TYPES',
    'CHANGE_PAYLOAD_FIELDS',
    'PLAN_SUMMARY_COMPONENT_FIELDS',
    'PLAN_SUMMARY_NUMERIC_FIELDS',
    'FORBIDDEN_KEY_TOKENS',
    'CHANGE_ERROR_CODES',
    'ChangeControlError',
    'is_terminal',
    'validate_transition',
    'validate_change_payload',
    'new_change_code',
]
