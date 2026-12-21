# -*- coding: utf-8 -*-
"""AI-L6 契约前置：扩展包（Extension Package）复合 manifest 与升级策略 owner。

边界（spec-layered-config-delivery-ai-coding §3.3/§3.4/§9 决策 1/2/3/5/7/9、
§15.15.6 #5）：
- 本模块只提供纯函数契约校验、确定性哈希与零写入计划；不建运行时表/API/UI/账本；
- components 复用 ``customizing_package`` owner 的 component 封闭集合与校验；
- 主数据种子仅允许 ``master_data_seed_refs`` 引用（委托
  ``master_data_seed_contract.validate_seed_ref``，不内嵌数据行）；
- code_extension 只引用受控扩展模块 manifest（复用 ``rule_extensions`` 的
  platform_compat 兼容矩阵与脚本载荷键拒绝）；
- 升级默认 pull；push 需 manifest ``push_allowed`` 与组件 managed 策略允许；
  含代码扩展默认 ``stage``，``upgrade`` 需显式迁移计划。
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import customizing_package as cp
from meta.core.master_data_seed_contract import (
    SeedContractError,
    validate_seed_ref,
)
from meta.core.rule_extensions import (
    EXTENSION_ID_PATTERN,
    SCRIPT_PAYLOAD_KEYS,
    parse_platform_compat,
    platform_compatible,
)
from meta.core.rule_package import PACKAGE_CODE_PATTERN, parse_version
from tools.lib.release_manifest import canonical_json_sha256

EXTENSION_FORMAT_VERSION = cp.PACKAGE_FORMAT_VERSION
EXTENSION_SUPPORTED_MAJOR = cp.SUPPORTED_FORMAT_MAJOR

#: §3.4 扩展包类型封闭集合
EXTENSION_PACKAGE_TYPES: Tuple[str, ...] = ('industry', 'partner', 'solution')
#: §3.4 生命周期：draft → published → deprecated → retired（仅向前）
EXTENSION_LIFECYCLE_STATES: Tuple[str, ...] = (
    'draft', 'published', 'deprecated', 'retired')
EXTENSION_LIFECYCLE_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'draft': ('published',),
    'published': ('deprecated', 'retired'),
    'deprecated': ('retired',),
    'retired': (),
}
#: §9 决策 7 升级模式 / 交付方式
UPGRADE_MODES: Tuple[str, ...] = ('update', 'upgrade', 'stage')
DELIVERY_MODES: Tuple[str, ...] = ('pull', 'push')
DEFAULT_DELIVERY_MODE = 'pull'
#: §9 决策 7 managed 属性封闭集合（默认基线可覆盖/租户可编辑/可升级）
MANAGED_ACCESS_VALUES: Tuple[str, ...] = ('editable', 'readonly')
MANAGED_OVERRIDE_VALUES: Tuple[str, ...] = ('overridable', 'locked')
MANAGED_UPGRADE_VALUES: Tuple[str, ...] = ('upgradable', 'locked')
MANAGED_CATEGORIES: Tuple[str, ...] = (
    'config', 'structural', 'security', 'code')
LOCKABLE_MANAGED_CATEGORIES: Tuple[str, ...] = (
    'structural', 'security', 'code')
DEFAULT_MANAGED_POLICY: Dict[str, Any] = {
    'access': 'editable',
    'override': 'overridable',
    'upgrade': 'upgradable',
    'category': 'config',
    'lock_reason': '',
    'push': False,
}
#: §9 决策 1 物理子包类别（配置基线 / 代码扩展 / 种子模板引用）
ARTIFACT_KINDS: Tuple[str, ...] = (
    'customizing_baseline', 'code_extension', 'seed_template_ref')
#: §9 决策 2 覆盖策略默认值（默认 preserve/skip，revert/delete 需显式审批）
OVERRIDE_DEFAULTS: Tuple[str, ...] = ('preserve', 'skip')
DEFAULT_OVERRIDE_BEHAVIOR = 'preserve'

MANAGED_PROPERTY_FIELDS: Tuple[str, ...] = (
    'component', 'access', 'override', 'upgrade',
    'category', 'lock_reason', 'push',
)
CODE_EXTENSION_FIELDS: Tuple[str, ...] = (
    'extension_id', 'version', 'checksum', 'platform_compat', 'signature',
)
CODE_EXTENSION_REQUIRED_FIELDS: Tuple[str, ...] = (
    'extension_id', 'version', 'checksum', 'platform_compat',
)
ARTIFACT_FIELDS: Tuple[str, ...] = ('kind', 'name', 'sha256')

EXTENSION_REQUIRED_FIELDS: Tuple[str, ...] = (
    'package_format_version', 'package_code', 'publisher', 'namespace',
    'package_type', 'version', 'platform_compat', 'depends_on',
    'upgrade_policy', 'override_policy', 'components',
    'code_extension', 'master_data_seed_refs', 'managed_properties',
    'artifacts',
)
# [PR-1.4 2026-12-20] dependencies 可选：语义同 package_registry_contract 依赖声明白名单
EXTENSION_OPTIONAL_FIELDS: Tuple[str, ...] = (
    'scope', 'push_allowed', 'dependencies')
EXTENSION_MANIFEST_FIELDS: Tuple[str, ...] = (
    EXTENSION_REQUIRED_FIELDS + EXTENSION_OPTIONAL_FIELDS)

#: §14.5 安装态表名与状态封闭词表（唯一代码 owner；YAML 不复制枚举）
INSTALLATION_TABLE = 'extension_package_installations'
INSTALLATION_STATUSES: Tuple[str, ...] = (
    'installed', 'upgraded', 'staged', 'rolled_back', 'uninstalled')
INSTALLATION_FIELDS: Tuple[str, ...] = (
    'tenant_id', 'publisher', 'namespace', 'package_code',
    'installed_version', 'package_type', 'status', 'managed_json',
    'source_deployment_id', 'installed_at', 'updated_at',
)
#: 安装态业务唯一键维度（配合 tenancy 的 tenant_id 组成唯一键）
INSTALLATION_KEY_FIELDS: Tuple[str, ...] = (
    'publisher', 'namespace', 'package_code')

EXTENSION_PACKAGE_INVALID = 'EXTENSION_PACKAGE_INVALID'
EXTENSION_SCHEMA_MAJOR_UNSUPPORTED = 'EXTENSION_SCHEMA_MAJOR_UNSUPPORTED'
EXTENSION_PLATFORM_INCOMPATIBLE = 'EXTENSION_PLATFORM_INCOMPATIBLE'
EXTENSION_COMPONENT_INVALID = 'EXTENSION_COMPONENT_INVALID'
EXTENSION_CODE_EXTENSION_INVALID = 'EXTENSION_CODE_EXTENSION_INVALID'
EXTENSION_SEED_REF_INVALID = 'EXTENSION_SEED_REF_INVALID'
EXTENSION_ARTIFACT_INVALID = 'EXTENSION_ARTIFACT_INVALID'
EXTENSION_ARTIFACT_MISSING = 'EXTENSION_ARTIFACT_MISSING'
EXTENSION_ARTIFACT_HASH_MISMATCH = 'EXTENSION_ARTIFACT_HASH_MISMATCH'
EXTENSION_MANAGED_POLICY_INVALID = 'EXTENSION_MANAGED_POLICY_INVALID'
EXTENSION_MANAGED_LOCK_FORBIDDEN = 'EXTENSION_MANAGED_LOCK_FORBIDDEN'
EXTENSION_UPGRADE_POLICY_INVALID = 'EXTENSION_UPGRADE_POLICY_INVALID'
EXTENSION_MIGRATION_PLAN_REQUIRED = 'EXTENSION_MIGRATION_PLAN_REQUIRED'
EXTENSION_OVERRIDE_POLICY_INVALID = 'EXTENSION_OVERRIDE_POLICY_INVALID'
EXTENSION_PUSH_NOT_ALLOWED = 'EXTENSION_PUSH_NOT_ALLOWED'
EXTENSION_VERSION_NOT_MONOTONIC = 'EXTENSION_VERSION_NOT_MONOTONIC'
EXTENSION_INVALID_LIFECYCLE_TRANSITION = (
    'EXTENSION_INVALID_LIFECYCLE_TRANSITION')
EXTENSION_LIFECYCLE_NOT_INSTALLABLE = 'EXTENSION_LIFECYCLE_NOT_INSTALLABLE'
EXTENSION_ERROR_CODES: Tuple[str, ...] = (
    EXTENSION_PACKAGE_INVALID,
    EXTENSION_SCHEMA_MAJOR_UNSUPPORTED,
    EXTENSION_PLATFORM_INCOMPATIBLE,
    EXTENSION_COMPONENT_INVALID,
    EXTENSION_CODE_EXTENSION_INVALID,
    EXTENSION_SEED_REF_INVALID,
    EXTENSION_ARTIFACT_INVALID,
    EXTENSION_ARTIFACT_MISSING,
    EXTENSION_ARTIFACT_HASH_MISMATCH,
    EXTENSION_MANAGED_POLICY_INVALID,
    EXTENSION_MANAGED_LOCK_FORBIDDEN,
    EXTENSION_UPGRADE_POLICY_INVALID,
    EXTENSION_MIGRATION_PLAN_REQUIRED,
    EXTENSION_OVERRIDE_POLICY_INVALID,
    EXTENSION_PUSH_NOT_ALLOWED,
    EXTENSION_VERSION_NOT_MONOTONIC,
    EXTENSION_INVALID_LIFECYCLE_TRANSITION,
    EXTENSION_LIFECYCLE_NOT_INSTALLABLE,
)

_VERSION_TEXT_RE = re.compile(r'^(\d+)\.(\d+)(?:\.(\d+))?$')
_PUBLISHER_RE = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
_NAMESPACE_RE = re.compile(r'^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$')
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')


class ExtensionPackageError(ValueError):
    """扩展包契约错误（携带稳定 owner 错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> ExtensionPackageError:
    return ExtensionPackageError(code, message)


def _non_empty_text(value: Any) -> str:
    return str(value or '').strip()


def _validate_format_version(value: Any) -> str:
    text = _non_empty_text(value)
    match = _VERSION_TEXT_RE.match(text)
    if not match:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'package_format_version 版本格式非法: %r' % (value,))
    if int(match.group(1)) != EXTENSION_SUPPORTED_MAJOR:
        raise _fail(
            EXTENSION_SCHEMA_MAJOR_UNSUPPORTED,
            'package_format_version major 不支持: %r（支持 major=%d）'
            % (value, EXTENSION_SUPPORTED_MAJOR))
    return text


def _validate_version(raw: Any, label: str) -> str:
    text = _non_empty_text(raw)
    try:
        parse_version(text)
    except ValueError as exc:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            '%s 非法: %s' % (label, exc)) from exc
    return text


def _normalize_scope(scope: Any) -> Any:
    if scope in (None, '', (), [], {}):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'scope 不能为空')
    if isinstance(scope, bool):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'scope 不能为布尔值')
    if isinstance(scope, Mapping):
        return copy.deepcopy(dict(scope))
    if isinstance(scope, (list, tuple)):
        values = [_non_empty_text(item) for item in scope]
        if not values or any(not item for item in values):
            raise _fail(EXTENSION_PACKAGE_INVALID, 'scope 列表不能含空项')
        return values
    return _non_empty_text(scope)


def _normalize_platform_compat(value: Any, platform_version: Any) -> str:
    text = _non_empty_text(value)
    if not text:
        raise _fail(EXTENSION_PACKAGE_INVALID, 'platform_compat 不能为空')
    try:
        parse_platform_compat(text)
    except ValueError as exc:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'platform_compat 非法: %s' % exc) from exc
    if platform_version is not None and not platform_compatible(
            text, str(platform_version)):
        raise _fail(
            EXTENSION_PLATFORM_INCOMPATIBLE,
            'platform_compat=%r 不兼容目标平台 %s'
            % (text, platform_version))
    return text


def _normalize_depends_on(raw: Any, package_code: str) -> List[str]:
    if raw in (None, (), []):
        return []
    if not isinstance(raw, (list, tuple)):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'depends_on 必须为列表')
    result: List[str] = []
    for item in raw:
        code = _non_empty_text(item)
        if not code or not PACKAGE_CODE_PATTERN.match(code):
            raise _fail(
                EXTENSION_PACKAGE_INVALID,
                'depends_on 含非法 package_code: %r' % (item,))
        if code == package_code:
            raise _fail(
                EXTENSION_PACKAGE_INVALID,
                '扩展包不能依赖自身: %s' % code)
        if code in result:
            raise _fail(
                EXTENSION_PACKAGE_INVALID,
                'depends_on 重复: %s' % code)
        result.append(code)
    return result


def _normalize_components(raw: Any) -> List[Dict[str, Any]]:
    if raw in (None, (), []):
        return []
    if not isinstance(raw, (list, tuple)):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'components 必须为列表')
    return [copy.deepcopy(dict(item)) for item in raw]


def _normalize_code_extensions(
        raw: Any, platform_version: Any) -> List[Dict[str, Any]]:
    if raw in (None, (), []):
        return []
    if not isinstance(raw, (list, tuple)):
        raise _fail(
            EXTENSION_CODE_EXTENSION_INVALID, 'code_extension 必须为列表')
    result: List[Dict[str, Any]] = []
    seen = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension 条目必须为对象')
        unknown = sorted(
            str(field) for field in item
            if str(field) not in CODE_EXTENSION_FIELDS)
        if unknown:
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension 含未知字段: %s' % ','.join(unknown))
        missing = [
            field for field in CODE_EXTENSION_REQUIRED_FIELDS
            if field not in item
        ]
        if missing:
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension 缺少字段: %s' % ','.join(missing))
        for value in item.values():
            if isinstance(value, Mapping):
                bad = sorted(set(value) & SCRIPT_PAYLOAD_KEYS)
                if bad:
                    raise _fail(
                        EXTENSION_CODE_EXTENSION_INVALID,
                        'code_extension 不得携带脚本载荷键: %s'
                        % ','.join(bad))
        extension_id = _non_empty_text(item.get('extension_id'))
        if not extension_id or not EXTENSION_ID_PATTERN.match(extension_id):
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension.extension_id 非法: %r'
                % (item.get('extension_id'),))
        if extension_id in seen:
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension.extension_id 重复: %s' % extension_id)
        seen.add(extension_id)
        version = _validate_version(
            item.get('version'), 'code_extension.version')
        checksum = _non_empty_text(item.get('checksum'))
        if not _SHA256_RE.match(checksum):
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension.checksum 必须为 64 位小写 sha256')
        compat = _non_empty_text(item.get('platform_compat'))
        if not compat:
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension.platform_compat 不能为空')
        try:
            parse_platform_compat(compat)
        except ValueError as exc:
            raise _fail(
                EXTENSION_CODE_EXTENSION_INVALID,
                'code_extension.platform_compat 非法: %s' % exc) from exc
        if platform_version is not None and not platform_compatible(
                compat, str(platform_version)):
            raise _fail(
                EXTENSION_PLATFORM_INCOMPATIBLE,
                'code_extension %s 不兼容目标平台 %s'
                % (extension_id, platform_version))
        result.append({
            'extension_id': extension_id,
            'version': version,
            'checksum': checksum,
            'platform_compat': compat,
            'signature': _non_empty_text(item.get('signature')),
        })
    return result


def _normalize_seed_refs(raw: Any) -> List[Dict[str, Any]]:
    if raw in (None, (), []):
        return []
    if not isinstance(raw, (list, tuple)):
        raise _fail(
            EXTENSION_SEED_REF_INVALID,
            'master_data_seed_refs 必须为列表（仅引用种子模板）')
    result: List[Dict[str, Any]] = []
    seen = set()
    for item in raw:
        try:
            ref = validate_seed_ref(item)
        except SeedContractError as exc:
            raise _fail(
                EXTENSION_SEED_REF_INVALID,
                '主数据种子引用非法: %s' % exc.message) from exc
        if ref['seed_code'] in seen:
            raise _fail(
                EXTENSION_SEED_REF_INVALID,
                'master_data_seed_refs 重复: %s' % ref['seed_code'])
        seen.add(ref['seed_code'])
        result.append(ref)
    return result


def _normalize_managed_properties(
        raw: Any,
        components: Sequence[Mapping[str, Any]],
        code_extensions: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    if raw in (None, ()):
        return []
    if not isinstance(raw, (list, tuple)):
        raise _fail(
            EXTENSION_MANAGED_POLICY_INVALID,
            'managed_properties 必须为列表')
    component_refs = {str(comp['kind']) for comp in components}
    code_refs = {
        'code_extension:%s' % entry['extension_id']
        for entry in code_extensions
    }
    valid_refs = component_refs | code_refs
    result: List[Dict[str, Any]] = []
    seen = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed_properties 条目必须为对象')
        unknown = sorted(
            str(field) for field in item
            if str(field) not in MANAGED_PROPERTY_FIELDS)
        if unknown:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed_properties 含未知字段: %s' % ','.join(unknown))
        component = _non_empty_text(item.get('component'))
        if not component or component not in valid_refs:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed_properties.component 未命中包内组件: %r'
                % (item.get('component'),))
        if component in seen:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed_properties.component 重复: %s' % component)
        seen.add(component)
        default_category = (
            'code' if component in code_refs else 'config')
        access = _non_empty_text(
            item.get('access')) or DEFAULT_MANAGED_POLICY['access']
        override = _non_empty_text(
            item.get('override')) or DEFAULT_MANAGED_POLICY['override']
        upgrade = _non_empty_text(
            item.get('upgrade')) or DEFAULT_MANAGED_POLICY['upgrade']
        category = _non_empty_text(item.get('category')) or default_category
        lock_reason = _non_empty_text(item.get('lock_reason'))
        push = item.get('push', DEFAULT_MANAGED_POLICY['push'])
        if access not in MANAGED_ACCESS_VALUES:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed access 非法: %r' % (access,))
        if override not in MANAGED_OVERRIDE_VALUES:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed override 非法: %r' % (override,))
        if upgrade not in MANAGED_UPGRADE_VALUES:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed upgrade 非法: %r' % (upgrade,))
        if category not in MANAGED_CATEGORIES:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed category 非法: %r' % (category,))
        if not isinstance(push, bool):
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                'managed push 必须为布尔值: %r' % (push,))
        locked = (
            access == 'readonly' or override == 'locked'
            or upgrade == 'locked')
        if locked and (
                category not in LOCKABLE_MANAGED_CATEGORIES
                or not lock_reason):
            raise _fail(
                EXTENSION_MANAGED_LOCK_FORBIDDEN,
                '仅结构/安全/代码组件可锁定且须给出 lock_reason: %s'
                % component)
        if push and locked:
            raise _fail(
                EXTENSION_MANAGED_POLICY_INVALID,
                '锁定组件不允许 push: %s' % component)
        result.append({
            'component': component,
            'access': access,
            'override': override,
            'upgrade': upgrade,
            'category': category,
            'lock_reason': lock_reason,
            'push': push,
        })
    result.sort(key=lambda entry: entry['component'])
    return result


def _expected_artifact_sha(kind: str, parts: Mapping[str, Any]) -> str:
    if kind == ARTIFACT_KINDS[0]:
        content = parts.get('components') or []
    elif kind == ARTIFACT_KINDS[1]:
        content = parts.get('code_extension') or []
    elif kind == ARTIFACT_KINDS[2]:
        content = parts.get('master_data_seed_refs') or []
    else:
        raise _fail(
            EXTENSION_ARTIFACT_INVALID,
            '未知 artifact kind: %r' % (kind,))
    return canonical_json_sha256({'kind': kind, 'content': content})


def expected_artifact_sha256(
        kind: str, manifest: Mapping[str, Any]) -> str:
    """按物理子包类别计算确定性 sha256（供构建工具与校验共用）。"""
    if not isinstance(manifest, Mapping):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'manifest 必须为对象')
    return _expected_artifact_sha(kind, manifest)


def _normalize_artifacts(
        raw: Any, parts: Mapping[str, Any]) -> List[Dict[str, Any]]:
    if not isinstance(raw, (list, tuple)):
        raise _fail(EXTENSION_ARTIFACT_INVALID, 'artifacts 必须为列表')
    present_kinds = []
    if parts.get('components'):
        present_kinds.append(ARTIFACT_KINDS[0])
    if parts.get('code_extension'):
        present_kinds.append(ARTIFACT_KINDS[1])
    if parts.get('master_data_seed_refs'):
        present_kinds.append(ARTIFACT_KINDS[2])
    declared: Dict[str, Dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, Mapping):
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact 条目必须为对象')
        unknown = sorted(
            str(field) for field in item
            if str(field) not in ARTIFACT_FIELDS)
        if unknown:
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact 含未知字段: %s' % ','.join(unknown))
        missing = [field for field in ARTIFACT_FIELDS if field not in item]
        if missing:
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact 缺少字段: %s' % ','.join(missing))
        kind = _non_empty_text(item.get('kind'))
        if kind not in ARTIFACT_KINDS:
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact kind 非法: %r' % (item.get('kind'),))
        if kind in declared:
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact kind 重复: %s' % kind)
        name = _non_empty_text(item.get('name'))
        if not name:
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact.name 不能为空: %s' % kind)
        sha = _non_empty_text(item.get('sha256'))
        if not _SHA256_RE.match(sha):
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact.sha256 必须为 64 位小写 sha256: %s' % kind)
        if kind not in present_kinds:
            raise _fail(
                EXTENSION_ARTIFACT_INVALID,
                'artifact 声明了无内容的子包: %s' % kind)
        expected = _expected_artifact_sha(kind, parts)
        if sha != expected:
            raise _fail(
                EXTENSION_ARTIFACT_HASH_MISMATCH,
                'artifact %s sha256 不一致（期望 %s）' % (kind, expected))
        declared[kind] = {
            'kind': kind, 'name': name, 'sha256': sha}
    missing_kinds = [
        kind for kind in present_kinds if kind not in declared]
    if missing_kinds:
        raise _fail(
            EXTENSION_ARTIFACT_MISSING,
            '缺少物理子包 artifact: %s' % ','.join(missing_kinds))
    return [declared[kind] for kind in present_kinds]


def _normalize_override_policy(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise _fail(
            EXTENSION_OVERRIDE_POLICY_INVALID,
            'override_policy 必须为对象')
    allowed = (
        'default', 'revert_requires_approval', 'delete_requires_approval')
    unknown = sorted(
        str(field) for field in raw if str(field) not in allowed)
    if unknown:
        raise _fail(
            EXTENSION_OVERRIDE_POLICY_INVALID,
            'override_policy 含未知字段: %s' % ','.join(unknown))
    default = _non_empty_text(
        raw.get('default')) or DEFAULT_OVERRIDE_BEHAVIOR
    if default not in OVERRIDE_DEFAULTS:
        raise _fail(
            EXTENSION_OVERRIDE_POLICY_INVALID,
            'override_policy.default 必须为 %s: %r'
            % ('/'.join(OVERRIDE_DEFAULTS), default))
    for flag in ('revert_requires_approval', 'delete_requires_approval'):
        value = raw.get(flag, True)
        if value is not True:
            raise _fail(
                EXTENSION_OVERRIDE_POLICY_INVALID,
                '%s 必须为 true（revert/delete 需显式审批）' % flag)
    return {
        'default': default,
        'revert_requires_approval': True,
        'delete_requires_approval': True,
    }


def default_upgrade_mode(manifest: Mapping[str, Any]) -> str:
    """含代码扩展默认 stage；纯配置基线默认 update（不删除）。"""
    code_extensions = manifest.get('code_extension') or ()
    return 'stage' if code_extensions else 'update'


def _normalize_upgrade_policy(
        raw: Any,
        *,
        manifest_push_allowed: bool,
        code_extensions: Sequence[Mapping[str, Any]],
        components: Sequence[Mapping[str, Any]],
        managed_properties: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise _fail(
            EXTENSION_UPGRADE_POLICY_INVALID,
            'upgrade_policy 必须为对象')
    allowed = ('mode', 'delivery', 'preserve_tenant_overrides',
               'migration_plan')
    unknown = sorted(
        str(field) for field in raw if str(field) not in allowed)
    if unknown:
        raise _fail(
            EXTENSION_UPGRADE_POLICY_INVALID,
            'upgrade_policy 含未知字段: %s' % ','.join(unknown))
    default_mode = default_upgrade_mode(
        {'code_extension': code_extensions})
    mode = _non_empty_text(raw.get('mode')) or default_mode
    if mode not in UPGRADE_MODES:
        raise _fail(
            EXTENSION_UPGRADE_POLICY_INVALID,
            'upgrade_policy.mode 非法: %r（合法: %s）'
            % (mode, '/'.join(UPGRADE_MODES)))
    delivery = _non_empty_text(
        raw.get('delivery')) or DEFAULT_DELIVERY_MODE
    if delivery not in DELIVERY_MODES:
        raise _fail(
            EXTENSION_UPGRADE_POLICY_INVALID,
            'upgrade_policy.delivery 非法: %r' % (delivery,))
    preserve = raw.get('preserve_tenant_overrides', True)
    if preserve is not True:
        raise _fail(
            EXTENSION_UPGRADE_POLICY_INVALID,
            'preserve_tenant_overrides 必须为 true（升级不得覆盖租户覆盖）')
    migration_plan = raw.get('migration_plan')
    if code_extensions and mode == 'update':
        raise _fail(
            EXTENSION_UPGRADE_POLICY_INVALID,
            '含 code_extension 的升级默认必须 stage/upgrade，不得 update')
    if mode == 'upgrade':
        if isinstance(migration_plan, Mapping):
            has_plan = bool(migration_plan)
        else:
            has_plan = bool(_non_empty_text(migration_plan))
        if not has_plan:
            raise _fail(
                EXTENSION_MIGRATION_PLAN_REQUIRED,
                'upgrade 模式必须提供显式 migration_plan')
    if delivery == 'push':
        if not manifest_push_allowed:
            raise _fail(
                EXTENSION_PUSH_NOT_ALLOWED,
                'push 交付需 manifest push_allowed=true')
        if mode != 'update' or code_extensions:
            raise _fail(
                EXTENSION_PUSH_NOT_ALLOWED,
                'push 仅允许纯配置低风险补丁（mode=update 且无代码扩展）')
        policies = {
            entry['component']: entry for entry in managed_properties}
        refs = [str(comp['kind']) for comp in components] + [
            'code_extension:%s' % entry['extension_id']
            for entry in code_extensions
        ]
        for ref in refs:
            policy = policies.get(ref)
            if not policy or not policy.get('push'):
                raise _fail(
                    EXTENSION_PUSH_NOT_ALLOWED,
                    'push 需组件 managed 策略显式允许: %s' % ref)
    normalized: Dict[str, Any] = {
        'mode': mode,
        'delivery': delivery,
        'preserve_tenant_overrides': True,
        'migration_plan': copy.deepcopy(migration_plan)
        if migration_plan not in (None, '', {}, []) else None,
    }
    return normalized


def validate_extension_manifest(
        manifest: Any,
        *,
        platform_version: Any = None) -> Dict[str, Any]:
    """校验并规范化扩展包复合 manifest（严格字段/子包拆分/升级策略）。"""
    if not isinstance(manifest, Mapping):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'manifest 必须为对象')
    unknown = sorted(
        str(field) for field in manifest
        if str(field) not in EXTENSION_MANIFEST_FIELDS)
    if unknown:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'manifest 含未知字段: %s' % ','.join(unknown))
    missing = [
        field for field in EXTENSION_REQUIRED_FIELDS
        if field not in manifest
    ]
    if missing:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'manifest 缺少字段: %s' % ','.join(missing))

    format_version = _validate_format_version(
        manifest.get('package_format_version'))
    package_code = _non_empty_text(manifest.get('package_code'))
    if not package_code or not PACKAGE_CODE_PATTERN.match(package_code):
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'package_code 非法: %r' % (manifest.get('package_code'),))
    publisher = _non_empty_text(manifest.get('publisher'))
    if not publisher or not _PUBLISHER_RE.match(publisher):
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'publisher 非法: %r' % (manifest.get('publisher'),))
    namespace = _non_empty_text(manifest.get('namespace'))
    if not namespace or not _NAMESPACE_RE.match(namespace):
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'namespace 非法: %r' % (manifest.get('namespace'),))
    package_type = _non_empty_text(manifest.get('package_type'))
    if package_type not in EXTENSION_PACKAGE_TYPES:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'package_type 非法: %r（合法: %s）'
            % (manifest.get('package_type'),
               '/'.join(EXTENSION_PACKAGE_TYPES)))
    version = _validate_version(manifest.get('version'), 'version')
    platform_compat = _normalize_platform_compat(
        manifest.get('platform_compat'), platform_version)
    depends_on = _normalize_depends_on(
        manifest.get('depends_on'), package_code)
    scope = _normalize_scope(manifest.get('scope', '*'))
    push_allowed = manifest.get('push_allowed', False)
    if not isinstance(push_allowed, bool):
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'push_allowed 必须为布尔值: %r' % (push_allowed,))

    raw_components = _normalize_components(manifest.get('components'))
    components: List[Dict[str, Any]] = []
    if raw_components:
        try:
            baseline = cp.validate_manifest({
                'package_format_version': format_version,
                'package_code': package_code,
                'publisher': publisher,
                'version': version,
                'scope': scope,
                'components': raw_components,
            })
        except cp.CustomizingPackageError as exc:
            raise _fail(
                EXTENSION_COMPONENT_INVALID,
                'components 非法: %s' % exc.message) from exc
        components = [
            copy.deepcopy(comp) for comp in baseline['components']]

    code_extensions = _normalize_code_extensions(
        manifest.get('code_extension'), platform_version)
    seed_refs = _normalize_seed_refs(manifest.get('master_data_seed_refs'))
    if not components and not code_extensions and not seed_refs:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            '扩展包不得为空（至少含 components/code_extension/种子引用之一）')

    managed_properties = _normalize_managed_properties(
        manifest.get('managed_properties'), components, code_extensions)
    parts = {
        'components': components,
        'code_extension': code_extensions,
        'master_data_seed_refs': seed_refs,
    }
    artifacts = _normalize_artifacts(manifest.get('artifacts'), parts)
    upgrade_policy = _normalize_upgrade_policy(
        manifest.get('upgrade_policy'),
        manifest_push_allowed=push_allowed,
        code_extensions=code_extensions,
        components=components,
        managed_properties=managed_properties,
    )
    override_policy = _normalize_override_policy(
        manifest.get('override_policy'))
    dependencies = _normalize_dependencies(manifest.get('dependencies'))

    return {
        'package_format_version': format_version,
        'package_code': package_code,
        'publisher': publisher,
        'namespace': namespace,
        'package_type': package_type,
        'version': version,
        'platform_compat': platform_compat,
        'depends_on': depends_on,
        'dependencies': dependencies,
        'scope': scope,
        'push_allowed': push_allowed,
        'upgrade_policy': upgrade_policy,
        'override_policy': override_policy,
        'components': components,
        'code_extension': code_extensions,
        'master_data_seed_refs': seed_refs,
        'managed_properties': managed_properties,
        'artifacts': artifacts,
    }


def _normalize_dependencies(raw: Any) -> List[Dict[str, Any]]:
    """校验/规范化可选 dependencies（约束语法/键白名单 fail-closed）。"""
    if raw in (None, ''):
        return []
    if not isinstance(raw, (list, tuple)):
        raise ExtensionPackageError(
            'EXTENSION_PACKAGE_INVALID', 'dependencies 必须为数组')
    from meta.core import package_registry_contract as registry
    specs: List[Dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ExtensionPackageError(
                'EXTENSION_PACKAGE_INVALID',
                'dependencies[%d] 必须为对象' % index)
        unknown = set(item) - {
            'package', 'package_code', 'publisher', 'namespace',
            'version_range', 'optional'}
        if unknown:
            raise ExtensionPackageError(
                'EXTENSION_PACKAGE_INVALID',
                'dependencies[%d] 含非白名单键: %s'
                % (index, sorted(unknown)))
        code = str(item.get('package_code') or item.get('package') or '').strip()
        if not code:
            raise ExtensionPackageError(
                'EXTENSION_PACKAGE_INVALID',
                'dependencies[%d] 缺少 package_code' % index)
        version_range = str(item.get('version_range') or '*').strip()
        try:
            registry.parse_constraint(version_range)
        except registry.PackageRegistryError as exc:
            raise ExtensionPackageError(
                'EXTENSION_PACKAGE_INVALID', exc.message) from exc
        specs.append({
            'package_code': code,
            'publisher': str(item.get('publisher') or '').strip() or None,
            'namespace': str(item.get('namespace') or '').strip() or None,
            'version_range': version_range,
            'optional': bool(item.get('optional')),
        })
    return specs


def _build_artifacts(parts: Mapping[str, Any]) -> List[Dict[str, str]]:
    artifacts: List[Dict[str, str]] = []
    names = {
        ARTIFACT_KINDS[0]: 'customizing_baseline.zip',
        ARTIFACT_KINDS[1]: 'code_extension.zip',
        ARTIFACT_KINDS[2]: 'seed_template_ref.json',
    }
    for kind in ARTIFACT_KINDS:
        key = {
            ARTIFACT_KINDS[0]: 'components',
            ARTIFACT_KINDS[1]: 'code_extension',
            ARTIFACT_KINDS[2]: 'master_data_seed_refs',
        }[kind]
        if not parts.get(key):
            continue
        artifacts.append({
            'kind': kind,
            'name': names[kind],
            'sha256': _expected_artifact_sha(kind, parts),
        })
    return artifacts


def build_extension_manifest(
        *,
        package_code: str,
        publisher: str,
        namespace: str,
        package_type: str,
        version: str,
        platform_compat: str,
        components: Sequence[Mapping[str, Any]] = (),
        code_extension: Sequence[Mapping[str, Any]] = (),
        master_data_seed_refs: Sequence[Mapping[str, Any]] = (),
        managed_properties: Sequence[Mapping[str, Any]] = (),
        upgrade_policy: Optional[Mapping[str, Any]] = None,
        override_policy: Optional[Mapping[str, Any]] = None,
        depends_on: Sequence[str] = (),
        dependencies: Sequence[Mapping[str, Any]] = (),
        push_allowed: bool = False,
        scope: Any = '*',
        package_format_version: str = EXTENSION_FORMAT_VERSION,
        platform_version: Any = None) -> Dict[str, Any]:
    """构建并校验扩展包复合 manifest；物理子包 artifact hash 自动派生。"""
    format_version = _validate_format_version(package_format_version)
    sealed_components: List[Dict[str, Any]] = []
    if components:
        try:
            baseline = cp.build_package_manifest(
                package_code=package_code,
                publisher=publisher,
                version=version,
                scope=scope,
                components=list(components),
                package_format_version=format_version,
            )
        except cp.CustomizingPackageError as exc:
            raise _fail(
                EXTENSION_COMPONENT_INVALID,
                'components 非法: %s' % exc.message) from exc
        sealed_components = baseline['components']
    normalized_code = _normalize_code_extensions(
        code_extension, platform_version)
    normalized_seed_refs = _normalize_seed_refs(master_data_seed_refs)
    parts = {
        'components': sealed_components,
        'code_extension': normalized_code,
        'master_data_seed_refs': normalized_seed_refs,
    }
    return validate_extension_manifest({
        'package_format_version': format_version,
        'package_code': package_code,
        'publisher': publisher,
        'namespace': namespace,
        'package_type': package_type,
        'version': version,
        'platform_compat': platform_compat,
        'depends_on': list(depends_on),
        'dependencies': list(dependencies),
        'scope': scope,
        'push_allowed': push_allowed,
        'upgrade_policy': dict(upgrade_policy or {}),
        'override_policy': dict(override_policy or {}),
        'components': sealed_components,
        'code_extension': normalized_code,
        'master_data_seed_refs': normalized_seed_refs,
        'managed_properties': list(managed_properties),
        'artifacts': _build_artifacts(parts),
    }, platform_version=platform_version)


def extension_manifest_sha256(manifest: Mapping[str, Any]) -> str:
    """规范化扩展包 manifest 的确定性 sha256（无时间戳/随机数）。"""
    normalized = validate_extension_manifest(manifest)
    return canonical_json_sha256(normalized)


def extension_manifest_json_schema() -> Dict[str, Any]:
    """由 owner 常量与 customizing_package registry 派生 JSON Schema。"""
    base = cp.manifest_json_schema()
    refs = [
        {'$ref': '#/$defs/component_' + kind}
        for kind in cp.COMPONENT_KINDS
    ]
    defs = {
        'component_' + kind: base['$defs']['component_' + kind]
        for kind in cp.COMPONENT_KINDS
    }
    defs['code_extension_entry'] = {
        'type': 'object',
        'additionalProperties': False,
        'required': list(CODE_EXTENSION_REQUIRED_FIELDS),
        'properties': {
            'extension_id': {
                'type': 'string', 'pattern': EXTENSION_ID_PATTERN.pattern,
            },
            'version': {
                'type': 'string', 'pattern': r'^\d+\.\d+\.\d+$',
            },
            'checksum': {
                'type': 'string', 'pattern': _SHA256_RE.pattern,
            },
            'platform_compat': {'type': 'string', 'minLength': 1},
            'signature': {'type': 'string'},
        },
    }
    defs['managed_property'] = {
        'type': 'object',
        'additionalProperties': False,
        'required': ['component'],
        'properties': {
            'component': {'type': 'string', 'minLength': 1},
            'access': {'enum': list(MANAGED_ACCESS_VALUES)},
            'override': {'enum': list(MANAGED_OVERRIDE_VALUES)},
            'upgrade': {'enum': list(MANAGED_UPGRADE_VALUES)},
            'category': {'enum': list(MANAGED_CATEGORIES)},
            'lock_reason': {'type': 'string'},
            'push': {'type': 'boolean'},
        },
    }
    defs['artifact'] = {
        'type': 'object',
        'additionalProperties': False,
        'required': list(ARTIFACT_FIELDS),
        'properties': {
            'kind': {'enum': list(ARTIFACT_KINDS)},
            'name': {'type': 'string', 'minLength': 1},
            'sha256': {'type': 'string', 'pattern': _SHA256_RE.pattern},
        },
    }
    return {
        '$schema': base['$schema'],
        'title': 'Extension Package Manifest',
        'type': 'object',
        'additionalProperties': False,
        'required': list(EXTENSION_REQUIRED_FIELDS),
        'properties': {
            'package_format_version': {
                'type': 'string', 'enum': [EXTENSION_FORMAT_VERSION],
            },
            'package_code': {
                'type': 'string', 'pattern': PACKAGE_CODE_PATTERN.pattern,
            },
            'publisher': {
                'type': 'string', 'pattern': _PUBLISHER_RE.pattern,
            },
            'namespace': {
                'type': 'string', 'pattern': _NAMESPACE_RE.pattern,
            },
            'package_type': {'enum': list(EXTENSION_PACKAGE_TYPES)},
            'version': {
                'type': 'string', 'pattern': r'^\d+\.\d+\.\d+$',
            },
            'platform_compat': {'type': 'string', 'minLength': 1},
            'depends_on': {
                'type': 'array',
                'items': {
                    'type': 'string', 'pattern': PACKAGE_CODE_PATTERN.pattern,
                },
                'uniqueItems': True,
            },
            'scope': {
                'oneOf': [
                    {'type': 'string', 'minLength': 1},
                    {'type': 'array', 'minItems': 1},
                    {'type': 'object', 'minProperties': 1},
                ],
            },
            'push_allowed': {'type': 'boolean'},
            'upgrade_policy': {
                'type': 'object',
                'additionalProperties': False,
                'properties': {
                    'mode': {'enum': list(UPGRADE_MODES)},
                    'delivery': {'enum': list(DELIVERY_MODES)},
                    'preserve_tenant_overrides': {'const': True},
                    'migration_plan': {'type': ['object', 'string', 'null']},
                },
            },
            'override_policy': {
                'type': 'object',
                'additionalProperties': False,
                'properties': {
                    'default': {'enum': list(OVERRIDE_DEFAULTS)},
                    'revert_requires_approval': {'const': True},
                    'delete_requires_approval': {'const': True},
                },
            },
            'components': {
                'type': 'array',
                'items': {'oneOf': refs},
            },
            'code_extension': {
                'type': 'array',
                'items': {'$ref': '#/$defs/code_extension_entry'},
            },
            'master_data_seed_refs': {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['seed_code', 'version', 'hash', 'scope'],
                    'properties': {
                        'seed_code': {'type': 'string', 'minLength': 1},
                        'version': {
                            'type': 'string',
                            'pattern': r'^\d+\.\d+\.\d+$',
                        },
                        'hash': {
                            'type': 'string', 'pattern': _SHA256_RE.pattern,
                        },
                        'scope': {
                            'oneOf': [
                                {'type': 'string', 'minLength': 1},
                                {'type': 'array', 'minItems': 1},
                                {'type': 'object', 'minProperties': 1},
                            ],
                        },
                    },
                },
            },
            'managed_properties': {
                'type': 'array',
                'items': {'$ref': '#/$defs/managed_property'},
            },
            'artifacts': {
                'type': 'array',
                'items': {'$ref': '#/$defs/artifact'},
            },
        },
        '$defs': defs,
    }


def decompose_extension_package(
        manifest: Mapping[str, Any],
        *,
        platform_version: Any = None) -> Dict[str, Any]:
    """按 §9 决策 1 显式拆出物理子包内容（不自动拆包写库）。"""
    normalized = validate_extension_manifest(
        manifest, platform_version=platform_version)
    baseline: Optional[Dict[str, Any]] = None
    if normalized['components']:
        baseline = cp.build_package_manifest(
            package_code=normalized['package_code'],
            publisher=normalized['publisher'],
            version=normalized['version'],
            scope=normalized['scope'],
            components=normalized['components'],
            package_format_version=normalized['package_format_version'],
        )
    return {
        'customizing_baseline': baseline,
        'code_extension': copy.deepcopy(normalized['code_extension']),
        'master_data_seed_refs': copy.deepcopy(
            normalized['master_data_seed_refs']),
        'artifacts': copy.deepcopy(normalized['artifacts']),
        'seed_track': 'independent_l4_seed',
        'extension_manifest_sha256': canonical_json_sha256(normalized),
    }


def plan_extension_package_apply(
        manifest: Mapping[str, Any],
        *,
        tenant_id: Any,
        existing_rows: Optional[Mapping[str, Any]] = None,
        base_rows: Optional[Mapping[str, Any]] = None,
        previous_version: Optional[str] = None,
        revert_requests: Sequence[Any] = (),
        approved_reverts: Sequence[Any] = (),
        platform_version: Any = None) -> Dict[str, Any]:
    """零写入扩展包应用计划：配置基线走 CP plan，种子仅引用独立 L4 轨。"""
    normalized = validate_extension_manifest(
        manifest, platform_version=platform_version)
    baseline: Optional[Dict[str, Any]] = None
    if normalized['components']:
        baseline = cp.build_package_manifest(
            package_code=normalized['package_code'],
            publisher=normalized['publisher'],
            version=normalized['version'],
            scope=normalized['scope'],
            components=normalized['components'],
            package_format_version=normalized['package_format_version'],
        )
    config_plan: Optional[Dict[str, Any]] = None
    if baseline is not None:
        config_plan = cp.plan_package_import(
            baseline,
            existing_rows,
            base_rows,
            tenant_id=tenant_id,
            revert_requests=revert_requests,
            approved_reverts=approved_reverts,
            previous_version=previous_version,
        )
    mode = normalized['upgrade_policy']['mode']
    plan: Dict[str, Any] = {
        'dry_run': True,
        'applied': False,
        'write_count': 0,
        'tenant_id': tenant_id,
        'package_code': normalized['package_code'],
        'package_type': normalized['package_type'],
        'version': normalized['version'],
        'previous_version': str(previous_version or ''),
        'extension_manifest_sha256': canonical_json_sha256(normalized),
        'delivery': normalized['upgrade_policy']['delivery'],
        'mode': mode,
        'requires_stage': (
            bool(normalized['code_extension']) or mode == 'stage'),
        'preserve_tenant_overrides': normalized['upgrade_policy'][
            'preserve_tenant_overrides'],
        'config_plan': config_plan,
        'seed_refs': copy.deepcopy(normalized['master_data_seed_refs']),
        'seed_track': 'independent_l4_seed',
        'code_extension': copy.deepcopy(normalized['code_extension']),
        'touches_master_data_rows': False,
    }
    plan['plan_hash'] = canonical_json_sha256(plan)
    return plan


def validate_version_bump(
        package_code: str,
        previous_version: str,
        new_version: str) -> str:
    """发布版本不可变且单调递增（previous < new），否则 fail-closed。"""
    code = _non_empty_text(package_code)
    if not code or not PACKAGE_CODE_PATTERN.match(code):
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'package_code 非法: %r' % (package_code,))
    try:
        previous = parse_version(_non_empty_text(previous_version))
    except ValueError as exc:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'previous_version 非法: %s' % exc) from exc
    new_text = _non_empty_text(new_version)
    try:
        new = parse_version(new_text)
    except ValueError as exc:
        raise _fail(
            EXTENSION_PACKAGE_INVALID,
            'new_version 非法: %s' % exc) from exc
    if new <= previous:
        raise _fail(
            EXTENSION_VERSION_NOT_MONOTONIC,
            '版本必须单调递增: %s %s -> %s'
            % (code, previous_version, new_version))
    return new_text


def manifest_identity(manifest: Mapping[str, Any]) -> Dict[str, str]:
    """提取扩展包安装态唯一标识维度（publisher/namespace/package_code/type）。"""
    if not isinstance(manifest, Mapping):
        raise _fail(EXTENSION_PACKAGE_INVALID, 'manifest 必须为对象')
    identity: Dict[str, str] = {}
    for field in ('publisher', 'namespace', 'package_code', 'package_type'):
        value = _non_empty_text(manifest.get(field))
        if not value:
            raise _fail(
                EXTENSION_PACKAGE_INVALID, 'manifest.%s 不能为空' % field)
        identity[field] = value
    return identity


def validate_install_lifecycle(state: Any = 'published') -> List[str]:
    """安装/升级前置生命周期门禁：draft/retired fail-closed，deprecated 给弃用提示。"""
    text = _non_empty_text(state) or 'published'
    if text not in EXTENSION_LIFECYCLE_STATES:
        raise _fail(
            EXTENSION_INVALID_LIFECYCLE_TRANSITION,
            '未知生命周期状态: %r（合法: %s）'
            % (state, '/'.join(EXTENSION_LIFECYCLE_STATES)))
    if text == 'draft':
        raise _fail(
            EXTENSION_LIFECYCLE_NOT_INSTALLABLE,
            'draft 生命周期扩展包不可安装/升级，需先发布为 published')
    if text == 'retired':
        raise _fail(
            EXTENSION_LIFECYCLE_NOT_INSTALLABLE,
            'retired 生命周期扩展包已退役，禁止安装/升级')
    warnings: List[str] = []
    if text == 'deprecated':
        warnings.append(
            '扩展包生命周期为 deprecated（已弃用），请规划迁移到替代包或版本')
    return warnings


def push_whitelist_components(manifest: Mapping[str, Any]) -> Tuple[str, ...]:
    """push 白名单：managed_properties 中显式 push=true 的组件引用集合。"""
    entries = manifest.get('managed_properties') or ()
    allowed = {
        str(entry.get('component'))
        for entry in entries
        if isinstance(entry, Mapping) and entry.get('push') is True}
    allowed.discard('')
    return tuple(sorted(allowed))


def validate_lifecycle_transition(current: str, target: str) -> str:
    """生命周期仅允许 draft → published → deprecated → retired。"""
    source = _non_empty_text(current)
    dest = _non_empty_text(target)
    if source not in EXTENSION_LIFECYCLE_STATES:
        raise _fail(
            EXTENSION_INVALID_LIFECYCLE_TRANSITION,
            '未知生命周期状态: %r' % (current,))
    if dest not in EXTENSION_LIFECYCLE_STATES:
        raise _fail(
            EXTENSION_INVALID_LIFECYCLE_TRANSITION,
            '未知生命周期状态: %r' % (target,))
    if dest not in EXTENSION_LIFECYCLE_TRANSITIONS[source]:
        raise _fail(
            EXTENSION_INVALID_LIFECYCLE_TRANSITION,
            '非法生命周期流转: %s -> %s' % (source, dest))
    return dest


__all__ = [
    'EXTENSION_FORMAT_VERSION',
    'EXTENSION_SUPPORTED_MAJOR',
    'EXTENSION_PACKAGE_TYPES',
    'EXTENSION_LIFECYCLE_STATES',
    'EXTENSION_LIFECYCLE_TRANSITIONS',
    'UPGRADE_MODES',
    'DELIVERY_MODES',
    'DEFAULT_DELIVERY_MODE',
    'MANAGED_ACCESS_VALUES',
    'MANAGED_OVERRIDE_VALUES',
    'MANAGED_UPGRADE_VALUES',
    'MANAGED_CATEGORIES',
    'LOCKABLE_MANAGED_CATEGORIES',
    'DEFAULT_MANAGED_POLICY',
    'ARTIFACT_KINDS',
    'OVERRIDE_DEFAULTS',
    'DEFAULT_OVERRIDE_BEHAVIOR',
    'MANAGED_PROPERTY_FIELDS',
    'CODE_EXTENSION_FIELDS',
    'CODE_EXTENSION_REQUIRED_FIELDS',
    'ARTIFACT_FIELDS',
    'EXTENSION_REQUIRED_FIELDS',
    'EXTENSION_OPTIONAL_FIELDS',
    'EXTENSION_MANIFEST_FIELDS',
    'EXTENSION_ERROR_CODES',
    'INSTALLATION_TABLE',
    'INSTALLATION_STATUSES',
    'INSTALLATION_FIELDS',
    'INSTALLATION_KEY_FIELDS',
    'ExtensionPackageError',
    'expected_artifact_sha256',
    'default_upgrade_mode',
    'validate_extension_manifest',
    'build_extension_manifest',
    'extension_manifest_sha256',
    'extension_manifest_json_schema',
    'decompose_extension_package',
    'plan_extension_package_apply',
    'validate_version_bump',
    'validate_lifecycle_transition',
    'manifest_identity',
    'validate_install_lifecycle',
    'push_whitelist_components',
]
