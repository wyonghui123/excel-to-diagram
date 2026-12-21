# -*- coding: utf-8 -*-
"""AI-L8 发布列车（Release Train）纯契约 owner。

边界（spec-layered-config-delivery-ai-coding §14.6）：
  · 本模块只持有核心版本兼容性、N-1 兼容矩阵、expand→migrate→contract
    迁移阶段声明、feature flag 词表与弃用窗口字段/校验函数；不读写 DB、
    不建发布编排系统；
  · 平台版本唯一真源仍为 ``meta.core.app_dependency.get_platform_version``；
  · schema（``feature_flag_overrides.yaml``）/拓扑/runbook 不复制词表，
    只引用本 owner；审计接入 ``rule_model_audit`` 的 doc_ssot/layered_delivery。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: 契约/代码 owner 标识（审计引用）
RELEASE_TRAIN_OWNER = 'meta/core/release_train_contract.py'
CORE_VERSION_OWNER = 'meta/core/app_dependency.py'
FEATURE_FLAG_RUNTIME_OWNER = 'meta/core/feature_flags.py'

RELEASE_TRAIN_SCHEMA_VERSION = '1.0'
RELEASE_TRAIN_SUPPORTED_MAJOR = 1

#: expand→migrate→contract 三阶段（仅向前；contract 必须晚于 expand 的发布）
MIGRATION_PHASES: Tuple[str, ...] = ('expand', 'migrate', 'contract')
MIGRATION_PHASE_ORDER: Dict[str, int] = {
    'expand': 0, 'migrate': 1, 'contract': 2}

#: feature flag 状态封闭词表（默认 off = fail-closed）
FEATURE_FLAG_STATES: Tuple[str, ...] = ('on', 'off')
DEFAULT_FEATURE_FLAG_STATE = 'off'

#: feature flag 覆盖表（独立轻量配置表，DDL 由 v631 迁移拥有）
FEATURE_FLAG_TABLE = 'feature_flag_overrides'
FEATURE_FLAG_FIELDS: Tuple[str, ...] = (
    'flag_name', 'state', 'updated_by', 'reason', 'updated_at')

#: 发布列车 feature flag 词表（唯一代码真源；默认全部关闭）
RELEASE_FEATURE_FLAGS: Dict[str, Dict[str, Any]] = {
    'ENABLE_EXTENSION_PACKAGE_INSTALL_RUNTIME': {
        'default': False,
        'description': '扩展包安装态/升级/回滚运行时开关（默认关闭）',
    },
    'ENABLE_SEED_RUNTIME_TRACK': {
        'default': False,
        'description': '独立 L4 种子运行时开关（默认关闭）',
    },
    'ENABLE_RELEASE_TRAIN_GATES': {
        'default': False,
        'description': '发布列车 expand/contract 门禁开关（默认关闭）',
    },
    'ENABLE_CHANGE_CONTROL_PLANE': {
        'default': False,
        'description': '统一变更控制面开关（默认关闭）',
    },
    'ENABLE_FLEET_ROLLOUT': {
        'default': False,
        'description': '多租户舰队渐进发布开关（默认关闭）',
    },
    'ENABLE_PACKAGE_REGISTRY': {
        'default': False,
        'description': '制品仓库与供应链信任开关（默认关闭）',
    },
    'ENABLE_AGENT_GOVERNANCE': {
        'default': False,
        'description': 'AI Agent 治理平面开关（默认关闭）',
    },
    'ENABLE_LEGACY_EXECUTION_PAYLOAD': {
        'default': False,
        'description': '旧 execution_payload 兼容过渡开关（默认关闭，启用写审计）',
    },
}

#: 弃用窗口必填字段与校验（日期采用 YYYY-MM-DD）
DEPRECATION_WINDOW_FIELDS: Tuple[str, ...] = (
    'deprecated_since', 'deprecated_until', 'replacement',
    'deprecation_reason',
)
DEPRECATION_WINDOW_REQUIRED_FIELDS: Tuple[str, ...] = (
    'deprecated_since', 'deprecated_until', 'replacement')

RELEASE_TRAIN_INVALID = 'RELEASE_TRAIN_INVALID'
RELEASE_TRAIN_SCHEMA_UNSUPPORTED = 'RELEASE_TRAIN_SCHEMA_UNSUPPORTED'
RELEASE_VERSION_INVALID = 'RELEASE_VERSION_INVALID'
RELEASE_N_MINUS_1_UNSUPPORTED = 'RELEASE_N_MINUS_1_UNSUPPORTED'
RELEASE_PACKAGE_FORMAT_UNSUPPORTED = 'RELEASE_PACKAGE_FORMAT_UNSUPPORTED'
RELEASE_MIGRATION_PHASE_INVALID = 'RELEASE_MIGRATION_PHASE_INVALID'
RELEASE_MIGRATION_EXPAND_BREAKING = 'RELEASE_MIGRATION_EXPAND_BREAKING'
RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND = (
    'RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND')
RELEASE_MIGRATION_CONTRACT_SAME_RELEASE = (
    'RELEASE_MIGRATION_CONTRACT_SAME_RELEASE')
RELEASE_MIGRATION_ORDER_INVALID = 'RELEASE_MIGRATION_ORDER_INVALID'
RELEASE_MIGRATION_SINGLE_STEP_BREAKING = (
    'RELEASE_MIGRATION_SINGLE_STEP_BREAKING')
RELEASE_DEPRECATION_WINDOW_INVALID = 'RELEASE_DEPRECATION_WINDOW_INVALID'
RELEASE_FEATURE_FLAG_UNKNOWN = 'RELEASE_FEATURE_FLAG_UNKNOWN'
RELEASE_FEATURE_FLAG_STATE_INVALID = 'RELEASE_FEATURE_FLAG_STATE_INVALID'
RELEASE_TRAIN_ERROR_CODES: Tuple[str, ...] = (
    RELEASE_TRAIN_INVALID,
    RELEASE_TRAIN_SCHEMA_UNSUPPORTED,
    RELEASE_VERSION_INVALID,
    RELEASE_N_MINUS_1_UNSUPPORTED,
    RELEASE_PACKAGE_FORMAT_UNSUPPORTED,
    RELEASE_MIGRATION_PHASE_INVALID,
    RELEASE_MIGRATION_EXPAND_BREAKING,
    RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND,
    RELEASE_MIGRATION_CONTRACT_SAME_RELEASE,
    RELEASE_MIGRATION_ORDER_INVALID,
    RELEASE_MIGRATION_SINGLE_STEP_BREAKING,
    RELEASE_DEPRECATION_WINDOW_INVALID,
    RELEASE_FEATURE_FLAG_UNKNOWN,
    RELEASE_FEATURE_FLAG_STATE_INVALID,
)

_VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')
_TRAIN_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9_.-]{0,63}$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


class ReleaseTrainError(ValueError):
    """发布列车契约错误（携带稳定 owner 错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str):
    return ReleaseTrainError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def parse_release_version(value: Any) -> Tuple[int, int, int]:
    """严格语义化版本 x.y.z → (major, minor, patch)。"""
    text = _text(value)
    match = _VERSION_RE.match(text)
    if not match:
        raise _fail(
            RELEASE_VERSION_INVALID, '版本格式非法（需 x.y.z）: %r' % (value,))
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _format_version(parts: Tuple[int, int, int]) -> str:
    return '%d.%d.%d' % parts


def previous_release_version(version: Any) -> str:
    """N-1 版本推导：patch>0 退 patch；否则退 minor；否则退 major。"""
    major, minor, patch = parse_release_version(version)
    if patch > 0:
        return _format_version((major, minor, patch - 1))
    if minor > 0:
        return _format_version((major, minor - 1, 0))
    if major > 0:
        return _format_version((major - 1, 0, 0))
    raise _fail(
        RELEASE_VERSION_INVALID, '无 N-1 版本可推导: %r' % (version,))


def current_core_version() -> str:
    """当前核心版本（复用平台版本唯一 owner app_dependency）。"""
    from meta.core import app_dependency
    return _format_version(parse_release_version(
        app_dependency.get_platform_version()))


def compatibility_matrix(core_version: Any = None) -> Dict[str, Any]:
    """N-1 兼容矩阵（契约只读视图）。"""
    current = _format_version(parse_release_version(
        core_version or current_core_version()))
    n_minus_1 = previous_release_version(current)
    from meta.core import customizing_package as cp
    return {
        'schema_version': RELEASE_TRAIN_SCHEMA_VERSION,
        'core_version': current,
        'n_minus_1_core_version': n_minus_1,
        'supported_core_versions': (n_minus_1, current),
        'package_format_majors': (int(cp.SUPPORTED_FORMAT_MAJOR),),
        'migration_phases': MIGRATION_PHASES,
        'feature_flags': tuple(RELEASE_FEATURE_FLAGS),
    }


def validate_n_minus_1_compatibility(
        target_core_versions: Any, *, current_core_version: Any = None,
        package_format_version: Any = None) -> Dict[str, Any]:
    """N-1 兼容校验：目标版本必须 ∈ {N-1, N}；包格式 major 必须受支持。"""
    current = _format_version(parse_release_version(
        current_core_version or current_core_version_fn()))
    n_minus_1 = previous_release_version(current)
    allowed = (n_minus_1, current)
    if isinstance(target_core_versions, (str, bytes)):
        targets = [_text(target_core_versions)]
    else:
        targets = [_text(item) for item in (target_core_versions or ())]
    if not targets:
        raise _fail(
            RELEASE_N_MINUS_1_UNSUPPORTED, '目标核心版本不能为空')
    normalized: List[str] = []
    for target in targets:
        try:
            canonical = _format_version(parse_release_version(target))
        except ReleaseTrainError as exc:
            raise _fail(
                RELEASE_N_MINUS_1_UNSUPPORTED,
                '目标核心版本非法: %r（%s）' % (target, exc.message)) from exc
        if canonical not in allowed:
            raise _fail(
                RELEASE_N_MINUS_1_UNSUPPORTED,
                '目标核心版本 %s 不在 N-1 兼容窗口 %r 内' % (canonical, allowed))
        normalized.append(canonical)
    if package_format_version is not None:
        text = _text(package_format_version)
        match = re.match(r'^(\d+)\.', text)
        if not match:
            raise _fail(
                RELEASE_PACKAGE_FORMAT_UNSUPPORTED,
                'package_format_version 非法: %r' % (package_format_version,))
        from meta.core import customizing_package as cp
        supported = int(cp.SUPPORTED_FORMAT_MAJOR)
        if int(match.group(1)) != supported:
            raise _fail(
                RELEASE_PACKAGE_FORMAT_UNSUPPORTED,
                'package_format_version major 不支持: %s（支持 major=%d）'
                % (text, supported))
    return {
        'current_core_version': current,
        'n_minus_1_core_version': n_minus_1,
        'targets': tuple(normalized),
        'package_format_version': (
            _text(package_format_version)
            if package_format_version is not None else None),
    }


def current_core_version_fn() -> str:
    """包装 current_core_version（便于测试 monkeypatch）。"""
    return current_core_version()


def validate_feature_flag(flag_name: Any, state: Any = None
                          ) -> Dict[str, Any]:
    """校验 feature flag 名称与状态（未知 flag fail-closed）。"""
    name = _text(flag_name)
    if name not in RELEASE_FEATURE_FLAGS:
        raise _fail(
            RELEASE_FEATURE_FLAG_UNKNOWN,
            '未登记的 feature flag: %r' % (flag_name,))
    definition = RELEASE_FEATURE_FLAGS[name]
    resolved = _text(state).lower() if state is not None else (
        'on' if definition.get('default') else DEFAULT_FEATURE_FLAG_STATE)
    if resolved not in FEATURE_FLAG_STATES:
        raise _fail(
            RELEASE_FEATURE_FLAG_STATE_INVALID,
            'feature flag 状态非法: %r（合法: on/off）' % (state,))
    return {
        'flag_name': name,
        'state': resolved,
        'default': bool(definition.get('default')),
        'description': str(definition.get('description') or ''),
    }


def _parse_date(value: Any, label: str) -> date:
    text = _text(value)
    if isinstance(value, (date, datetime)):
        return value if isinstance(value, date) else value.date()
    if not _DATE_RE.match(text):
        raise _fail(
            RELEASE_DEPRECATION_WINDOW_INVALID,
            '弃用窗口 %s 必须为 YYYY-MM-DD: %r' % (label, value))
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError as exc:
        raise _fail(
            RELEASE_DEPRECATION_WINDOW_INVALID,
            '弃用窗口 %s 日期非法: %r' % (label, value)) from exc


def validate_deprecation_window(record: Mapping[str, Any], *,
                                today: Any = None) -> Dict[str, Any]:
    """弃用窗口字段校验：必填、截止晚于起始、返回窗口天数与是否过期。"""
    if not isinstance(record, Mapping):
        raise _fail(
            RELEASE_DEPRECATION_WINDOW_INVALID, '弃用窗口声明必须为对象')
    missing = [
        field for field in DEPRECATION_WINDOW_REQUIRED_FIELDS
        if not _text(record.get(field))
    ]
    if missing:
        raise _fail(
            RELEASE_DEPRECATION_WINDOW_INVALID,
            '弃用窗口缺少必填字段: %s' % ','.join(missing))
    since = _parse_date(record.get('deprecated_since'), 'deprecated_since')
    until = _parse_date(record.get('deprecated_until'), 'deprecated_until')
    if until <= since:
        raise _fail(
            RELEASE_DEPRECATION_WINDOW_INVALID,
            '弃用窗口 deprecated_until 必须晚于 deprecated_since')
    if today is None:
        today_value = date.today()
    elif isinstance(today, (date, datetime)):
        today_value = today if isinstance(today, date) else today.date()
    else:
        today_value = _parse_date(today, 'today')
    window_days = (until - since).days
    remaining_days = (until - today_value).days
    return {
        'deprecated_since': since.isoformat(),
        'deprecated_until': until.isoformat(),
        'replacement': _text(record.get('replacement')),
        'deprecation_reason': _text(record.get('deprecation_reason')),
        'window_days': window_days,
        'remaining_days': remaining_days,
        'expired': remaining_days < 0,
    }


def validate_migration_declaration(declaration: Mapping[str, Any]
                                   ) -> Dict[str, Any]:
    """校验单条迁移阶段声明（expand→migrate→contract 三阶段约束）。"""
    if not isinstance(declaration, Mapping):
        raise _fail(RELEASE_TRAIN_INVALID, '迁移声明必须为对象')
    phases = declaration.get('phases')
    if phases is not None:
        if not isinstance(phases, (list, tuple)) or len(phases) != 1:
            raise _fail(
                RELEASE_MIGRATION_SINGLE_STEP_BREAKING,
                '单个 Migration 只能声明一个阶段，禁止单步 expand+contract 破坏 N-1')
        declaration = dict(declaration)
        declaration['phase'] = phases[0]
    declaration_id = _text(declaration.get('id'))
    if not declaration_id:
        raise _fail(RELEASE_TRAIN_INVALID, '迁移声明缺少 id')
    phase = _text(declaration.get('phase'))
    if phase not in MIGRATION_PHASES:
        raise _fail(
            RELEASE_MIGRATION_PHASE_INVALID,
            '迁移阶段非法: %r（合法: %s）'
            % (declaration.get('phase'), '/'.join(MIGRATION_PHASES)))
    release_version = _format_version(parse_release_version(
        declaration.get('release_version')))
    depends_on_raw = declaration.get('depends_on') or ()
    if isinstance(depends_on_raw, (str, bytes)):
        depends_on_raw = [depends_on_raw]
    depends_on = tuple(_text(item) for item in depends_on_raw if _text(item))
    breaking = bool(declaration.get('breaking', False))
    if phase == 'expand' and breaking:
        raise _fail(
            RELEASE_MIGRATION_EXPAND_BREAKING,
            'expand 阶段只能新增/兼容，不得声明 breaking: %s' % declaration_id)
    if phase == 'contract' and not depends_on:
        raise _fail(
            RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND,
            'contract 阶段必须声明 depends_on（前置 expand 声明）: %s'
            % declaration_id)
    chain_id = _text(declaration.get('chain_id')) or declaration_id
    return {
        'id': declaration_id,
        'phase': phase,
        'release_version': release_version,
        'chain_id': chain_id,
        'depends_on': depends_on,
        'breaking': breaking,
        'description': _text(declaration.get('description')),
    }


def validate_migration_sequence(
        declarations: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """校验整条迁移链：expand→migrate→contract 有序，contract 不得同版本。"""
    if not isinstance(declarations, (list, tuple)):
        raise _fail(RELEASE_TRAIN_INVALID, '迁移声明序列必须为列表')
    normalized = [
        validate_migration_declaration(item) for item in declarations]
    chains: Dict[str, List[Dict[str, Any]]] = {}
    for item in normalized:
        chains.setdefault(item['chain_id'], []).append(item)
    for chain_id, items in chains.items():
        phases_seen: List[str] = []
        for item in items:
            phase = item['phase']
            if phases_seen and (
                    MIGRATION_PHASE_ORDER[phase]
                    < MIGRATION_PHASE_ORDER[phases_seen[-1]]):
                raise _fail(
                    RELEASE_MIGRATION_ORDER_INVALID,
                    '迁移链 %s 阶段乱序: %s 不得出现在 %s 之后'
                    % (chain_id, phase, phases_seen[-1]))
            phases_seen.append(phase)
        expand_items = [i for i in items if i['phase'] == 'expand']
        migrate_items = [i for i in items if i['phase'] == 'migrate']
        contract_items = [i for i in items if i['phase'] == 'contract']
        if contract_items:
            if not expand_items:
                raise _fail(
                    RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND,
                    '迁移链 %s 的 contract 缺少前置 expand' % chain_id)
            latest_expand = max(
                parse_release_version(i['release_version'])
                for i in expand_items)
            for item in contract_items:
                if parse_release_version(item['release_version']) <= \
                        latest_expand:
                    raise _fail(
                        RELEASE_MIGRATION_CONTRACT_SAME_RELEASE,
                        '迁移链 %s 的 contract(%s) 必须晚于 expand 发布版本'
                        % (chain_id, item['release_version']))
                for dep in item['depends_on']:
                    if not any(i['id'] == dep for i in items):
                        raise _fail(
                            RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND,
                            '迁移链 %s 的 contract 依赖不存在: %s'
                            % (chain_id, dep))
            if migrate_items and [
                    i['phase'] for i in items
            ] != sorted(
                    [i['phase'] for i in items],
                    key=lambda p: MIGRATION_PHASE_ORDER[p]):
                raise _fail(
                    RELEASE_MIGRATION_ORDER_INVALID,
                    '迁移链 %s 阶段顺序必须为 expand→migrate→contract'
                    % chain_id)
    return normalized


def validate_release_train(record: Mapping[str, Any]) -> Dict[str, Any]:
    """发布列车声明总校验（版本/兼容/flag/弃用窗口/迁移序列）。"""
    if not isinstance(record, Mapping):
        raise _fail(RELEASE_TRAIN_INVALID, '发布列车声明必须为对象')
    schema_version = _text(record.get('schema_version')
                           or RELEASE_TRAIN_SCHEMA_VERSION)
    match = re.match(r'^(\d+)(?:\.\d+)*$', schema_version)
    if not match or int(match.group(1)) != RELEASE_TRAIN_SUPPORTED_MAJOR:
        raise _fail(
            RELEASE_TRAIN_SCHEMA_UNSUPPORTED,
            '发布列车 schema_version major 不支持: %r'
            % (record.get('schema_version'),))
    train = _text(record.get('train'))
    if not train or not _TRAIN_NAME_RE.match(train):
        raise _fail(
            RELEASE_TRAIN_INVALID, '发布列车名称非法: %r' % (record.get('train'),))
    core_version = _format_version(parse_release_version(
        record.get('core_version')))
    expected_n_minus_1 = previous_release_version(core_version)
    declared_n_minus_1 = _format_version(parse_release_version(
        record.get('n_minus_1_core_version')))
    if declared_n_minus_1 != expected_n_minus_1:
        raise _fail(
            RELEASE_N_MINUS_1_UNSUPPORTED,
            'n_minus_1_core_version=%s 与推导值 %s 不一致'
            % (declared_n_minus_1, expected_n_minus_1))
    validate_n_minus_1_compatibility(
        [core_version, declared_n_minus_1],
        current_core_version=core_version,
        package_format_version=record.get('package_format_version'))
    flags_raw = record.get('feature_flags') or {}
    if not isinstance(flags_raw, Mapping):
        raise _fail(RELEASE_TRAIN_INVALID, 'feature_flags 必须为对象')
    flags: Dict[str, str] = {}
    for flag_name, state in flags_raw.items():
        flags[str(flag_name)] = validate_feature_flag(flag_name, state)['state']
    windows_raw = record.get('deprecation_windows') or {}
    if not isinstance(windows_raw, Mapping):
        raise _fail(RELEASE_TRAIN_INVALID, 'deprecation_windows 必须为对象')
    windows = {
        str(name): validate_deprecation_window(window)
        for name, window in windows_raw.items()
    }
    migrations = validate_migration_sequence(
        list(record.get('migrations') or ()))
    return {
        'schema_version': schema_version,
        'train': train,
        'core_version': core_version,
        'n_minus_1_core_version': declared_n_minus_1,
        'package_format_version': _text(record.get('package_format_version')),
        'feature_flags': flags,
        'deprecation_windows': windows,
        'migrations': migrations,
    }


def env_flag_token(raw: Any) -> Optional[bool]:
    """环境变量/配置 token → bool；非法 token 返回 None（调用方 fail-closed）。"""
    token = _text(raw).lower()
    if token in ('1', 'true', 'on', 'yes'):
        return True
    if token in ('0', 'false', 'off', 'no'):
        return False
    return None


__all__ = [
    'RELEASE_TRAIN_OWNER',
    'CORE_VERSION_OWNER',
    'FEATURE_FLAG_RUNTIME_OWNER',
    'RELEASE_TRAIN_SCHEMA_VERSION',
    'RELEASE_TRAIN_SUPPORTED_MAJOR',
    'MIGRATION_PHASES',
    'MIGRATION_PHASE_ORDER',
    'FEATURE_FLAG_STATES',
    'DEFAULT_FEATURE_FLAG_STATE',
    'FEATURE_FLAG_TABLE',
    'FEATURE_FLAG_FIELDS',
    'RELEASE_FEATURE_FLAGS',
    'DEPRECATION_WINDOW_FIELDS',
    'DEPRECATION_WINDOW_REQUIRED_FIELDS',
    'RELEASE_TRAIN_ERROR_CODES',
    'ReleaseTrainError',
    'parse_release_version',
    'previous_release_version',
    'current_core_version',
    'compatibility_matrix',
    'validate_n_minus_1_compatibility',
    'validate_feature_flag',
    'validate_deprecation_window',
    'validate_migration_declaration',
    'validate_migration_sequence',
    'validate_release_train',
    'env_flag_token',
]
