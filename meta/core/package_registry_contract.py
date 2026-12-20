# -*- coding: utf-8 -*-
"""制品仓库与供应链信任（Package Registry）纯契约 owner。

边界（spec-saas-transport-agent-governance §4.3.6/§4.4.4/§5.4/§8.4/§8.5/§17.2）：
  · 只持有制品/签名状态词表、semver 版本约束解析与依赖解析、
    制品元数据白名单校验与签名策略；不读写 DB、不存二进制/密钥；
  · 版本解析复用 ``release_train_contract.parse_release_version``；
  · EP 包类型引用 ``extension_package_contract.EXTENSION_PACKAGE_TYPES``，不复制枚举。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

PACKAGE_REGISTRY_OWNER = 'meta/core/package_registry_contract.py'

#: 封闭词表：制品状态（唯一真源，§4.4.4）
ARTIFACT_STATUSES: Tuple[str, ...] = (
    'uploaded', 'verified', 'published', 'deprecated', 'revoked')
#: 合法制品状态迁移（§4.4.4）
ARTIFACT_ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'uploaded': ('verified', 'revoked'),
    'verified': ('published', 'revoked'),
    'published': ('deprecated', 'revoked'),
    'deprecated': ('revoked',),
    'revoked': (),
}
#: 封闭词表：签名状态
SIGNATURE_STATUSES: Tuple[str, ...] = (
    'unsigned', 'verified', 'failed', 'revoked')
#: 签名策略模式（§8.2/§17.10 D-07）
SIGNATURE_POLICY_MODES: Tuple[str, ...] = ('enforce', 'warn', 'off')
DEFAULT_SIGNATURE_POLICY: Dict[str, str] = {
    'production': 'enforce',
    'staging': 'warn',
    'integration': 'warn',
    'dev': 'off',
}
#: CP 制品类型（EP 类型只读引用 extension_package_contract）
CP_PACKAGE_TYPE = 'customizing'

#: metadata_json 白名单键（§4.3.6）
ARTIFACT_METADATA_FIELDS: Tuple[str, ...] = (
    'dependencies', 'component_kinds', 'counts')
ARTIFACT_FIELDS: Tuple[str, ...] = (
    'publisher', 'namespace', 'package_code', 'package_version',
    'package_type', 'format_version', 'platform_compat',
    'manifest_sha256', 'package_sha256', 'signature_status', 'signature_ref',
    'sbom_ref', 'provenance_ref', 'size_bytes', 'storage_uri', 'status',
    'metadata', 'metadata_json', 'published_at', 'verified_at', 'created_at')
FORBIDDEN_KEY_TOKENS: Tuple[str, ...] = (
    'payload', 'binary', 'blob', 'bytes', 'content', 'secret', 'password',
    'passwd', 'token', 'credential', 'private_key', 'api_key', 'authorization',
)

#: 错误码（§5.4 owner；REGISTRY_*）
REGISTRY_VERSION_IMMUTABLE = 'REGISTRY_VERSION_IMMUTABLE'
REGISTRY_SIGNATURE_INVALID = 'REGISTRY_SIGNATURE_INVALID'
REGISTRY_DEPENDENCY_UNRESOLVED = 'REGISTRY_DEPENDENCY_UNRESOLVED'
REGISTRY_INVALID = 'REGISTRY_INVALID'
REGISTRY_CONSTRAINT_INVALID = 'REGISTRY_CONSTRAINT_INVALID'
REGISTRY_ERROR_CODES: Tuple[str, ...] = (
    REGISTRY_VERSION_IMMUTABLE,
    REGISTRY_SIGNATURE_INVALID,
    REGISTRY_DEPENDENCY_UNRESOLVED,
    REGISTRY_INVALID,
    REGISTRY_CONSTRAINT_INVALID,
)

_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_CLAUSE_OPS = ('>=', '<=', '>', '<', '=', '^', '~')
_TOKEN_RE = re.compile(r'(>=|<=|>|<|=|\^|~)?\s*(\d+\.\d+\.\d+)')
_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9_.-]{0,119}$')


class PackageRegistryError(ValueError):
    """制品仓库契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> PackageRegistryError:
    return PackageRegistryError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _parse_version(value: Any, *, code: str = REGISTRY_INVALID) -> Tuple[int, int, int]:
    from meta.core import release_train_contract as rt
    try:
        return rt.parse_release_version(value)
    except rt.ReleaseTrainError as exc:
        raise _fail(code, exc.message) from exc


def validate_transition(current: Any, next_status: Any) -> bool:
    """校验制品状态迁移（非法抛 REGISTRY_INVALID）。"""
    cur = _text(current)
    nxt = _text(next_status)
    if cur not in ARTIFACT_STATUSES or nxt not in ARTIFACT_STATUSES:
        raise _fail(
            REGISTRY_INVALID,
            '制品状态非法: %r -> %r' % (current, next_status))
    if nxt not in ARTIFACT_ALLOWED_TRANSITIONS.get(cur, ()):
        raise _fail(
            REGISTRY_INVALID, '非法制品状态迁移: %s -> %s' % (cur, nxt))
    return True


def parse_constraint(constraint: Any) -> Dict[str, Any]:
    """解析受限 semver 约束（精确/^/~/比较组合/*；拒绝任意表达式）。"""
    if isinstance(constraint, Mapping) and 'clauses' in constraint:
        return dict(constraint)
    text = _text(constraint)
    if not text:
        raise _fail(REGISTRY_CONSTRAINT_INVALID, '版本约束不能为空')
    if text == '*':
        return {'raw': text, 'allow_any': True, 'clauses': ()}
    clauses: List[Dict[str, Any]] = []
    position = 0
    for match in _TOKEN_RE.finditer(text):
        gap = text[position:match.start()]
        if gap.strip():
            raise _fail(
                REGISTRY_CONSTRAINT_INVALID,
                '版本约束包含非法片段 %r: %r' % (gap, constraint))
        op = match.group(1) or '='
        version_text = match.group(2)
        parts = _parse_version(
            version_text, code=REGISTRY_CONSTRAINT_INVALID)
        clauses.append({'op': op, 'version': parts})
        position = match.end()
    if not clauses or text[position:].strip():
        raise _fail(
            REGISTRY_CONSTRAINT_INVALID,
            '版本约束格式非法: %r' % (constraint,))
    return {'raw': text, 'allow_any': False, 'clauses': tuple(clauses)}


def _clause_ok(
    version: Tuple[int, int, int],
    op: str,
    base: Tuple[int, int, int],
) -> bool:
    if op == '=':
        return version == base
    if op == '^':
        return version[0] == base[0] and version >= base
    if op == '~':
        return version[:2] == base[:2] and version >= base
    if op == '>=':
        return version >= base
    if op == '>':
        return version > base
    if op == '<=':
        return version <= base
    if op == '<':
        return version < base
    raise _fail(REGISTRY_CONSTRAINT_INVALID, '未知比较运算符: %r' % (op,))


def satisfies(version: Any, constraint: Any) -> bool:
    """判断版本是否满足受限 semver 约束。"""
    parts = _parse_version(version)
    parsed = parse_constraint(constraint)
    if parsed.get('allow_any'):
        return True
    return all(
        _clause_ok(parts, clause['op'], tuple(clause['version']))
        for clause in parsed.get('clauses') or ())


def _iter_dependency_specs(source: Mapping[str, Any]) -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []
    dependencies = source.get('dependencies')
    if isinstance(dependencies, (list, tuple)):
        for item in dependencies:
            if isinstance(item, str):
                specs.append({
                    'package_code': item, 'version_range': '*',
                    'optional': False})
                continue
            if not isinstance(item, Mapping):
                raise _fail(
                    REGISTRY_INVALID, '依赖声明必须为对象: %r' % (item,))
            unknown = set(item) - {
                'package', 'package_code', 'publisher', 'namespace',
                'version_range', 'optional'}
            if unknown:
                raise _fail(
                    REGISTRY_INVALID,
                    '依赖声明含非白名单键: %s' % sorted(unknown))
            code = _text(item.get('package_code') or item.get('package'))
            if not code:
                raise _fail(REGISTRY_INVALID, '依赖声明缺少 package_code')
            specs.append({
                'package_code': code,
                'publisher': _text(item.get('publisher')) or None,
                'namespace': _text(item.get('namespace')) or None,
                'version_range': _text(item.get('version_range') or '*'),
                'optional': bool(item.get('optional')),
            })
    depends_on = source.get('depends_on')
    if isinstance(depends_on, (list, tuple)):
        for item in depends_on:
            code = _text(item)
            if code:
                specs.append({
                    'package_code': code, 'version_range': '*',
                    'optional': False})
    return specs


def _artifact_version(entry: Mapping[str, Any]) -> str:
    return _text(
        entry.get('package_version') or entry.get('version'))


def _artifact_key(entry: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (
        _text(entry.get('publisher')),
        _text(entry.get('namespace')),
        _text(entry.get('package_code') or entry.get('package')),
    )


def _platform_compatible(
    entry: Mapping[str, Any], platform_version: Optional[Any]
) -> bool:
    if platform_version is None:
        return True
    compat = _text(entry.get('platform_compat'))
    if not compat or compat == '*':
        return True
    try:
        return satisfies(platform_version, compat)
    except PackageRegistryError:
        return False


def resolve_dependencies(
    manifest: Any,
    available: Any,
    *,
    platform_version: Any = None,
) -> Dict[str, Any]:
    """解析依赖约束并选最高兼容已发布版本（不可解/环/自依赖 fail-closed）。"""
    if not isinstance(manifest, Mapping):
        raise _fail(REGISTRY_INVALID, 'manifest 必须为对象')
    if not isinstance(available, (list, tuple)):
        raise _fail(REGISTRY_INVALID, 'available 必须为制品列表')
    root_publisher = _text(manifest.get('publisher'))
    root_namespace = _text(manifest.get('namespace'))
    root_code = _text(manifest.get('package_code'))
    root_key = (root_publisher, root_namespace, root_code)

    entries: List[Dict[str, Any]] = []
    for item in available:
        if not isinstance(item, Mapping):
            raise _fail(REGISTRY_INVALID, '可用制品条目必须为对象')
        status = _text(item.get('status') or 'published').lower()
        version_text = _artifact_version(item)
        if not version_text:
            continue
        _parse_version(version_text)
        entry = dict(item)
        entry['_version'] = _parse_version(version_text)
        entry['_status'] = status
        entries.append(entry)

    resolved: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    order: List[Tuple[str, str, str]] = []
    skipped: List[Dict[str, Any]] = []
    stack: List[Tuple[str, str, str]] = []

    def _visit(spec: Mapping[str, Any], required_by: str) -> None:
        code = _text(spec.get('package_code'))
        publisher = _text(spec.get('publisher') or root_publisher)
        namespace = _text(spec.get('namespace') or root_namespace)
        key = (publisher, namespace, code)
        if key == root_key and root_code:
            raise _fail(
                REGISTRY_DEPENDENCY_UNRESOLVED,
                '依赖禁止自引用: %s（由 %s）' % (code, required_by))
        if key in stack:
            raise _fail(
                REGISTRY_DEPENDENCY_UNRESOLVED,
                '依赖存在环: %s' % ' -> '.join(
                    [item[2] for item in stack] + [code]))
        parsed_constraint = parse_constraint(spec.get('version_range') or '*')
        candidates = []
        for entry in entries:
            if entry['_status'] != 'published':
                continue
            if _artifact_key(entry) != key:
                continue
            if not _platform_compatible(entry, platform_version):
                continue
            if parsed_constraint['allow_any'] or satisfies(
                    _artifact_version(entry), parsed_constraint):
                candidates.append(entry)
        if not candidates:
            if spec.get('optional'):
                skipped.append({
                    'package_code': code,
                    'version_range': parsed_constraint['raw'],
                    'required_by': required_by,
                })
                return
            raise _fail(
                REGISTRY_DEPENDENCY_UNRESOLVED,
                '依赖不可解: %s %s（由 %s）'
                % (code, parsed_constraint['raw'], required_by))
        chosen = max(candidates, key=lambda item: item['_version'])
        existing = resolved.get(key)
        if existing is not None:
            if existing['_version'] == chosen['_version']:
                return
            if satisfies(_artifact_version(existing), parsed_constraint):
                return
            raise _fail(
                REGISTRY_DEPENDENCY_UNRESOLVED,
                '依赖版本冲突: %s 已解析 %s，无法满足 %s'
                % (code, _artifact_version(existing), parsed_constraint['raw']))
        resolved[key] = chosen
        stack.append(key)
        for child in _iter_dependency_specs(chosen):
            _visit(child, code)
        stack.pop()
        order.append(key)

    for spec in _iter_dependency_specs(manifest):
        _visit(spec, root_code or 'manifest')

    resolved_items = []
    for key in order:
        entry = resolved[key]
        resolved_items.append({
            'publisher': key[0],
            'namespace': key[1],
            'package_code': key[2],
            'package_version': _artifact_version(entry),
            'package_sha256': _text(entry.get('package_sha256')) or None,
        })
    return {
        'resolved': tuple(resolved_items),
        'install_order': tuple(item['package_code'] for item in resolved_items),
        'skipped_optional': tuple(skipped),
    }


def _assert_no_forbidden_keys(value: Any, path: str = 'metadata') -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if lowered in ('payload', 'binary', 'blob') or any(
                    token in lowered for token in (
                        'payload', 'secret', 'password', 'passwd', 'token',
                        'credential', 'private_key', 'api_key',
                        'authorization')):
                raise _fail(
                    REGISTRY_INVALID,
                    '%s 禁止包含敏感/二进制键: %s' % (path, key_text))
            _assert_no_forbidden_keys(item, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_forbidden_keys(item, '%s[%d]' % (path, index))
    elif isinstance(value, (bytes, bytearray)):
        raise _fail(REGISTRY_INVALID, '%s 禁止二进制值' % path)


def _validate_artifact_metadata_json(meta: Any) -> Dict[str, Any]:
    if meta is None:
        return {'dependencies': (), 'component_kinds': (), 'counts': {}}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except (ValueError, TypeError) as exc:
            raise _fail(REGISTRY_INVALID, 'metadata_json 解析失败') from exc
    if not isinstance(meta, Mapping):
        raise _fail(REGISTRY_INVALID, 'metadata 必须为对象')
    _assert_no_forbidden_keys(meta, 'metadata')
    unknown = set(meta) - set(ARTIFACT_METADATA_FIELDS)
    if unknown:
        raise _fail(
            REGISTRY_INVALID, 'metadata 含非白名单键: %s' % sorted(unknown))
    deps_raw = meta.get('dependencies') or ()
    if not isinstance(deps_raw, (list, tuple)):
        raise _fail(REGISTRY_INVALID, 'metadata.dependencies 必须为列表')
    deps = []
    for index, item in enumerate(deps_raw):
        if not isinstance(item, Mapping):
            raise _fail(
                REGISTRY_INVALID,
                'metadata.dependencies[%d] 必须为对象' % index)
        unknown_dep = set(item) - {'package', 'version_range', 'optional'}
        if unknown_dep:
            raise _fail(
                REGISTRY_INVALID,
                'metadata.dependencies[%d] 含非白名单键: %s'
                % (index, sorted(unknown_dep)))
        package = _text(item.get('package'))
        if not package:
            raise _fail(
                REGISTRY_INVALID,
                'metadata.dependencies[%d] 缺少 package' % index)
        version_range = _text(item.get('version_range') or '*')
        parse_constraint(version_range)
        deps.append({
            'package': package,
            'version_range': version_range,
            'optional': bool(item.get('optional')),
        })
    kinds_raw = meta.get('component_kinds') or ()
    if not isinstance(kinds_raw, (list, tuple)):
        raise _fail(REGISTRY_INVALID, 'metadata.component_kinds 必须为列表')
    kinds = tuple(_text(item) for item in kinds_raw if _text(item))
    counts_raw = meta.get('counts') or {}
    if not isinstance(counts_raw, Mapping):
        raise _fail(REGISTRY_INVALID, 'metadata.counts 必须为对象')
    counts: Dict[str, int] = {}
    for key, value in counts_raw.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise _fail(
                REGISTRY_INVALID,
                'metadata.counts.%s 必须为非负整数' % key)
        counts[str(key)] = value
    return {
        'dependencies': tuple(deps),
        'component_kinds': kinds,
        'counts': counts,
    }


def _validate_package_type(package_type: Any) -> str:
    from meta.core import extension_package_contract as ep
    allowed = (CP_PACKAGE_TYPE,) + tuple(ep.EXTENSION_PACKAGE_TYPES)
    text = _text(package_type)
    if not text:
        return CP_PACKAGE_TYPE
    if text not in allowed:
        raise _fail(
            REGISTRY_INVALID,
            'package_type 非法: %r（合法: %s）'
            % (package_type, '/'.join(allowed)))
    return text


def validate_artifact_metadata(meta: Any) -> Dict[str, Any]:
    """校验制品登记元数据（白名单键/摘要形状；拒绝 payload/二进制/密钥键）。"""
    if not isinstance(meta, Mapping):
        raise _fail(REGISTRY_INVALID, '制品元数据必须为对象')
    _assert_no_forbidden_keys(meta, 'artifact')
    unknown = set(meta) - set(ARTIFACT_FIELDS)
    if unknown:
        raise _fail(
            REGISTRY_INVALID, '制品元数据含非白名单键: %s' % sorted(unknown))
    publisher = _text(meta.get('publisher'))
    namespace = _text(meta.get('namespace'))
    package_code = _text(meta.get('package_code'))
    for label, value in (
            ('publisher', publisher), ('namespace', namespace),
            ('package_code', package_code)):
        if not value or not _NAME_RE.match(value):
            raise _fail(REGISTRY_INVALID, '%s 非法: %r' % (label, value))
    package_version = _text(meta.get('package_version'))
    _parse_version(package_version)
    package_sha256 = _text(meta.get('package_sha256')).lower()
    if not _SHA256_RE.match(package_sha256):
        raise _fail(
            REGISTRY_INVALID, 'package_sha256 必须为 64 位十六进制')
    manifest_sha256 = _text(meta.get('manifest_sha256')).lower() or None
    if manifest_sha256 is not None and not _SHA256_RE.match(manifest_sha256):
        raise _fail(
            REGISTRY_INVALID, 'manifest_sha256 必须为 64 位十六进制')
    signature_status = _text(
        meta.get('signature_status') or 'unsigned').lower()
    if signature_status not in SIGNATURE_STATUSES:
        raise _fail(
            REGISTRY_INVALID,
            'signature_status 非法: %r（合法: %s）'
            % (meta.get('signature_status'), '/'.join(SIGNATURE_STATUSES)))
    status = _text(meta.get('status') or 'uploaded').lower()
    if status not in ARTIFACT_STATUSES:
        raise _fail(
            REGISTRY_INVALID,
            '制品 status 非法: %r（合法: %s）'
            % (meta.get('status'), '/'.join(ARTIFACT_STATUSES)))
    size_bytes = meta.get('size_bytes', 0)
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) \
            or size_bytes < 0:
        raise _fail(REGISTRY_INVALID, 'size_bytes 必须为非负整数')
    metadata_source = meta.get('metadata')
    if metadata_source is None:
        metadata_source = meta.get('metadata_json')
    metadata = _validate_artifact_metadata_json(metadata_source)
    return {
        'publisher': publisher,
        'namespace': namespace,
        'package_code': package_code,
        'package_version': package_version,
        'package_type': _validate_package_type(meta.get('package_type')),
        'format_version': _text(meta.get('format_version')) or None,
        'platform_compat': _text(meta.get('platform_compat')) or None,
        'manifest_sha256': manifest_sha256,
        'package_sha256': package_sha256,
        'signature_status': signature_status,
        'signature_ref': _text(meta.get('signature_ref')) or None,
        'sbom_ref': _text(meta.get('sbom_ref')) or None,
        'provenance_ref': _text(meta.get('provenance_ref')) or None,
        'size_bytes': size_bytes,
        'storage_uri': _text(meta.get('storage_uri')) or None,
        'status': status,
        'metadata': metadata,
        'published_at': _text(meta.get('published_at')) or None,
        'verified_at': _text(meta.get('verified_at')) or None,
        'created_at': _text(meta.get('created_at')) or None,
    }


def validate_signature_policy(
    policy: Any = None,
    *,
    env: Any = 'production',
) -> Dict[str, Any]:
    """解析并校验签名策略（production 默认 enforce；staging 可 warn）。"""
    env_text = _text(env).lower()
    if not env_text:
        raise _fail(REGISTRY_INVALID, 'env 不能为空')
    if policy is None:
        policy = {}
    if not isinstance(policy, Mapping):
        raise _fail(REGISTRY_INVALID, '签名策略必须为对象')
    unknown = set(policy) - set(DEFAULT_SIGNATURE_POLICY) - {'default'}
    if unknown:
        raise _fail(
            REGISTRY_INVALID, '签名策略含未知键: %s' % sorted(unknown))
    for key, value in policy.items():
        if _text(value).lower() not in SIGNATURE_POLICY_MODES:
            raise _fail(
                REGISTRY_INVALID,
                '签名策略模式非法: %s=%r（合法: %s）'
                % (key, value, '/'.join(SIGNATURE_POLICY_MODES)))
    mode = _text(
        policy.get(env_text) or policy.get('default')
        or DEFAULT_SIGNATURE_POLICY.get(env_text) or 'warn').lower()
    if mode not in SIGNATURE_POLICY_MODES:
        raise _fail(REGISTRY_INVALID, '签名策略模式非法: %r' % (mode,))
    return {
        'env': env_text,
        'mode': mode,
        'require_signature': mode == 'enforce',
        'allow_unsigned': mode in ('warn', 'off'),
        'record_unsigned': mode == 'warn',
    }


__all__ = [
    'PACKAGE_REGISTRY_OWNER',
    'ARTIFACT_STATUSES',
    'ARTIFACT_ALLOWED_TRANSITIONS',
    'SIGNATURE_STATUSES',
    'SIGNATURE_POLICY_MODES',
    'DEFAULT_SIGNATURE_POLICY',
    'CP_PACKAGE_TYPE',
    'REGISTRY_ERROR_CODES',
    'PackageRegistryError',
    'validate_transition',
    'parse_constraint',
    'satisfies',
    'resolve_dependencies',
    'validate_artifact_metadata',
    'validate_signature_policy',
]
