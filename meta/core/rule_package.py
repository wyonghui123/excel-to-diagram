# -*- coding: utf-8 -*-
"""Rule Package owner 契约（spec-rule-model-evolution §15.3.1 / §15.0.1 / M9c-0）。

唯一持有包分层/状态/组件目标/清单字段/码格式/版本约束解析器/错误码常量；
schema、bundle v2 package、package service、CLI、审计必须消费本模块。
"""
from __future__ import annotations

import os
import re
from typing import Any, Iterable, Mapping, Optional, Tuple

PACKAGE_LAYERS: Tuple[str, ...] = ('base', 'partner', 'tenant')
PACKAGE_STATUSES: Tuple[str, ...] = ('staged', 'installed', 'disabled', 'rolled_back')
PACKAGE_COMPONENT_TARGETS: Tuple[str, ...] = (
    'decision_table', 'decision_definition', 'decision_variant')
PACKAGE_MANIFEST_FIELDS: Tuple[str, ...] = (
    'publisher', 'package_id', 'version', 'layer',
    'display_name', 'description', 'requires')
#: bundle package.requires 条目字段（由 PACKAGE_MANIFEST_FIELDS 场景派生，不用自由 JSON）
PACKAGE_REQUIRES_FIELDS: Tuple[str, ...] = (
    'publisher', 'package_id', 'version_constraint')
PACKAGE_CODE_PATTERN = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
#: base 层包仅允许平台/受信任发行方；partner 层强制规则 key 命名空间前缀
BASE_PACKAGE_PUBLISHERS: Tuple[str, ...] = ('platform',)
PACKAGE_STRICT_ENV = 'RULE_PACKAGE_STRICT'
_PACKAGE_PART_PATTERN = re.compile(r'^[a-z][a-z0-9_-]*$')

RULE_PACKAGE_INVALID = 'RULE_PACKAGE_INVALID'
RULE_PACKAGE_DEP_UNKNOWN = 'RULE_PACKAGE_DEP_UNKNOWN'
RULE_PACKAGE_DEP_VERSION_MISMATCH = 'RULE_PACKAGE_DEP_VERSION_MISMATCH'
RULE_PACKAGE_DEP_DISABLED = 'RULE_PACKAGE_DEP_DISABLED'
RULE_PACKAGE_DEP_CYCLE = 'RULE_PACKAGE_DEP_CYCLE'
RULE_PACKAGE_NAMESPACE_INVALID = 'RULE_PACKAGE_NAMESPACE_INVALID'
RULE_PACKAGE_KEY_CONFLICT = 'RULE_PACKAGE_KEY_CONFLICT'
RULE_PACKAGE_ROLLBACK_CONFLICT = 'RULE_PACKAGE_ROLLBACK_CONFLICT'
RULE_PACKAGE_BASE_LOCKED = 'RULE_PACKAGE_BASE_LOCKED'
RULE_PACKAGE_IN_USE = 'RULE_PACKAGE_IN_USE'
RULE_PACKAGE_READONLY = 'RULE_PACKAGE_READONLY'
RULE_PACKAGE_REQUIRED = 'RULE_PACKAGE_REQUIRED'

RULE_PACKAGE_ERROR_CODES: Tuple[str, ...] = (
    RULE_PACKAGE_INVALID,
    RULE_PACKAGE_DEP_UNKNOWN,
    RULE_PACKAGE_DEP_VERSION_MISMATCH,
    RULE_PACKAGE_DEP_DISABLED,
    RULE_PACKAGE_DEP_CYCLE,
    RULE_PACKAGE_NAMESPACE_INVALID,
    RULE_PACKAGE_KEY_CONFLICT,
    RULE_PACKAGE_ROLLBACK_CONFLICT,
    RULE_PACKAGE_BASE_LOCKED,
    RULE_PACKAGE_IN_USE,
    RULE_PACKAGE_READONLY,
    RULE_PACKAGE_REQUIRED,
)

_VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')
_CONSTRAINT_RE = re.compile(r'^(>=)?\s*(\d+\.\d+\.\d+)$')


def is_valid_package_code(code: Any) -> bool:
    return bool(PACKAGE_CODE_PATTERN.match(str(code or '')))


def parse_version(raw: Any) -> Tuple[int, int, int]:
    text = str(raw or '').strip()
    match = _VERSION_RE.match(text)
    if not match:
        raise ValueError('[%s] 非法版本号: %r' % (RULE_PACKAGE_INVALID, raw))
    return tuple(int(part) for part in match.groups())


def parse_version_constraint(raw: Any) -> Tuple[str, Tuple[int, int, int]]:
    """解析依赖版本约束：精确 x.y.z 或 >=x.y.z。"""
    text = str(raw or '').strip()
    match = _CONSTRAINT_RE.match(text)
    if not match:
        raise ValueError('[%s] 非法版本约束: %r' % (RULE_PACKAGE_INVALID, raw))
    operator = match.group(1) or '=='
    return operator, parse_version(match.group(2))


def version_satisfies(version: Any, constraint: Any) -> bool:
    operator, expected = parse_version_constraint(constraint)
    actual = parse_version(version)
    if operator == '>=':
        return actual >= expected
    return actual == expected


def validate_package_code(code: Any) -> str:
    """校验包 code（供生成/导入/查询统一调用），非法抛 RULE_PACKAGE_INVALID。"""
    text = str(code or '')
    if not is_valid_package_code(text):
        raise ValueError('[%s] 非法包 code: %r' % (RULE_PACKAGE_INVALID, code))
    return text


def build_package_code(publisher: Any, package_id: Any, version: Any) -> str:
    """由 publisher/package_id/version 生成确定性包 code（owner 唯一生成器）。"""
    pub = str(publisher or '').strip()
    pid = str(package_id or '').strip()
    for label, part in (('publisher', pub), ('package_id', pid)):
        if not _PACKAGE_PART_PATTERN.match(part):
            raise ValueError(
                '[%s] 非法包 %s: %r' % (RULE_PACKAGE_INVALID, label, part))
    parse_version(version)
    code = '%s.%s.%s' % (pub, pid, str(version).strip())
    if len(code) > 64:
        raise ValueError(
            '[%s] 包 code 超过 64 字符: %r' % (RULE_PACKAGE_INVALID, code))
    return validate_package_code(code)


def is_base_publisher(publisher: Any) -> bool:
    return str(publisher or '').strip() in BASE_PACKAGE_PUBLISHERS


def validate_base_publisher(layer: Any, publisher: Any) -> None:
    """base 层只允许白名单 publisher；partner/tenant 不限制。"""
    if layer not in PACKAGE_LAYERS:
        raise ValueError(
            '[%s] 非法包分层: %r' % (RULE_PACKAGE_INVALID, layer))
    if layer == 'base' and not is_base_publisher(publisher):
        raise ValueError(
            '[%s] base 包 publisher 不在白名单 %s: %r'
            % (RULE_PACKAGE_BASE_LOCKED, BASE_PACKAGE_PUBLISHERS, publisher))


def package_namespace_prefix(publisher: Any, package_id: Any) -> str:
    """partner 包规则 key 的强制命名空间前缀：<publisher>_<package_id>_。"""
    pub = str(publisher or '').strip()
    pid = str(package_id or '').strip()
    for label, part in (('publisher', pub), ('package_id', pid)):
        if not _PACKAGE_PART_PATTERN.match(part):
            raise ValueError(
                '[%s] 非法命名空间 %s: %r'
                % (RULE_PACKAGE_NAMESPACE_INVALID, label, part))
    return '%s_%s_' % (pub, pid)


def missing_namespace_keys(
        layer: Any, publisher: Any, package_id: Any,
        rule_keys: Iterable[Any]) -> Tuple[str, ...]:
    """返回未遵守 partner 前缀的规则 key；base/tenant 不强制前缀返回空。"""
    if layer not in PACKAGE_LAYERS:
        raise ValueError(
            '[%s] 非法包分层: %r' % (RULE_PACKAGE_INVALID, layer))
    if layer != 'partner':
        return ()
    prefix = package_namespace_prefix(publisher, package_id)
    return tuple(
        str(key) for key in (rule_keys or ())
        if not str(key).startswith(prefix))


def validate_package_namespace(
        layer: Any, publisher: Any, package_id: Any,
        rule_keys: Iterable[Any]) -> None:
    missing = missing_namespace_keys(layer, publisher, package_id, rule_keys)
    if missing:
        prefix = package_namespace_prefix(publisher, package_id)
        raise ValueError(
            '[%s] partner 包规则 key 必须以 %r 开头: %s'
            % (RULE_PACKAGE_NAMESPACE_INVALID, prefix, ', '.join(missing)))


def find_dependency_cycle(
        edges: Mapping[str, Iterable[Any]]) -> Optional[Tuple[str, ...]]:
    """纯函数依赖环检测；返回首个确定性环路径 (a, b, ..., a) 或 None。"""
    normalized = {
        str(node): tuple(sorted({str(dep) for dep in (deps or ())}))
        for node, deps in (edges or {}).items()
    }
    nodes = set(normalized)
    for deps in normalized.values():
        nodes.update(deps)
    state = {}
    stack = []

    def visit(node):
        state[node] = 1
        stack.append(node)
        for dep in normalized.get(node, ()):
            if state.get(dep) == 1:
                start = stack.index(dep)
                return tuple(stack[start:] + [dep])
            if state.get(dep, 0) == 0:
                found = visit(dep)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in sorted(nodes):
        if state.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return None


def validate_dependency_graph(edges: Mapping[str, Iterable[Any]]) -> None:
    cycle = find_dependency_cycle(edges)
    if cycle:
        raise ValueError(
            '[%s] 包依赖存在环: %s'
            % (RULE_PACKAGE_DEP_CYCLE, ' -> '.join(cycle)))


def package_strict_mode_enabled(value: Optional[str] = None) -> bool:
    """严格模式默认关闭（RULE_PACKAGE_STRICT=0 兼容存量）。"""
    raw = os.environ.get(PACKAGE_STRICT_ENV, '0') if value is None else value
    return str(raw or '').strip().lower() in ('1', 'true', 'yes', 'on')
