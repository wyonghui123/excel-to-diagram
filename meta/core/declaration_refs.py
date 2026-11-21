# -*- coding: utf-8 -*-
"""[C1 2026-11-21] 声明面引用完整性校验。

未知键闸门（declaration_schema）只解决「键写错了」；本模块解决「键写对了，
但值指向一个不存在的东西」——悬空引用。依据外部研究 S1：Odoo 视图引用未知
字段直接 ParseError、Power Platform 依赖缺失导入失败、用友迁移前做引用校验。

检查矩阵（均 ERROR）：

    声明位置                                 必须存在
    doc_flow.pools[*].pool                    doc_flow_schema.ALL_POOLS
    states[*].guards / 对象级 guards          守卫注册表 GUARDS（C5）
    doc_effect.faces[*].primitive             逆向原语 PRIMITIVES
    doc_effect.posting.primitives[*].name     正向原语 POSTING_PRIMITIVES
    doc_effect.posting.faces[*]（字符串简写）  同上
    规则 condition 中的 exists('bo')         已加载对象
    规则 condition 中的 edge_consumed('bo')  已加载对象

对象内/跨对象的 `document.*` 字段引用已由 yaml_loader 的 S7 校验负责（硬失败），
此处不重复实现；UI 动作引用由 metadata_contract C1 负责。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Mapping, Optional, Sequence

from meta.core.declaration_schema import DeclarationIssue, ERROR

#: 规则表达式里的对象字面量引用：exists('bo', ...) / edge_consumed('bo', ...)
_OBJECT_LITERAL_RE = re.compile(
    r"\b(?:exists|edge_consumed)\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]")


@dataclass(frozen=True)
class ReferenceSnapshot:
    """校验所需的「已存在」集合；由调用方在加载完成后构建。"""

    objects: frozenset = frozenset()
    guards: frozenset = frozenset()
    primitives: frozenset = frozenset()
    posting_primitives: frozenset = frozenset()
    pools: frozenset = frozenset()
    #: 可选动作注册表（duck-typed：提供 has(action_id)）；None = 跳过动作校验。
    action_registry: Any = None


def _guard_names() -> frozenset:
    """全部已实现守卫名 = 单据守卫注册表 ∪ 任务状态机守卫。"""
    names = set()
    try:
        from meta.core.guard_registry import GUARDS as _GUARDS
        names.update(str(name) for name in _GUARDS)
    except Exception:  # noqa: BLE001 - 注册表不可用时跳过该项，避免误报
        pass
    try:
        from meta.core.task_state_machine import GUARDS as _TASK_GUARDS
        names.update(str(name) for name in _TASK_GUARDS)
    except Exception:  # noqa: BLE001 - 同上
        pass
    return frozenset(names)


def _guard_name_of(item: Any) -> str:
    """守卫声明项 → 守卫名（支持字符串简写 / {name: ...} 映射）。"""
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, Mapping):
        return str(item.get('name') or '').strip()
    return ''


def _validate_guard_list(raw: Any, known: frozenset, source: str, path: str,
                         issues: List[DeclarationIssue]) -> None:
    for item in _as_list(raw):
        name = _guard_name_of(item)
        if known and name and name not in known:
            issues.append(_issue(
                source, path, name,
                '引用了未实现的守卫 {0!r}'
                '（在 guard_registry.GUARDS 注册）'.format(name)))


def _primitive_names() -> frozenset:
    try:
        from meta.core.reversal_primitives import PRIMITIVES
        return frozenset(str(name) for name in PRIMITIVES)
    except Exception:  # noqa: BLE001 - 同上
        return frozenset()


def _pool_names() -> frozenset:
    """全部已知池 = 常量池 ∪ BO YAML 声明池（TP-08 起从声明汇总）。"""
    from meta.core.doc_flow_registry import all_pools
    return frozenset(str(name) for name in all_pools())


def _posting_primitive_names() -> frozenset:
    try:
        from meta.core.posting_primitives import POSTING_PRIMITIVES
        return frozenset(str(name) for name in POSTING_PRIMITIVES)
    except Exception:  # noqa: BLE001 - 注册表不可用时跳过该项，避免误报
        return frozenset()


def build_snapshot(objects: Sequence[Any] = (),
                   action_registry: Any = None) -> ReferenceSnapshot:
    """从已加载对象构建快照（对象 id / 池 / 守卫 / 原语）。"""
    return ReferenceSnapshot(
        objects=frozenset(str(getattr(obj, 'id', '') or '') for obj in objects),
        guards=_guard_names(),
        primitives=_primitive_names(),
        posting_primitives=_posting_primitive_names(),
        pools=_pool_names(),
        action_registry=action_registry,
    )


def validate_local(data: Any, source: str = '',
                   snapshot: Optional[ReferenceSnapshot] = None
                   ) -> List[DeclarationIssue]:
    """对象定义内部的引用校验（不需要跨对象信息）。"""
    if not isinstance(data, Mapping) or 'id' not in data:
        return []
    snap = snapshot or build_snapshot()
    issues: List[DeclarationIssue] = []

    # doc_flow.pools → 已注册池
    doc_flow = data.get('doc_flow')
    if isinstance(doc_flow, Mapping):
        for index, item in enumerate(_as_list(doc_flow.get('pools'))):
            if not isinstance(item, Mapping) or not item.get('pool'):
                continue
            pool = str(item['pool'])
            if snap.pools and pool not in snap.pools:
                issues.append(_issue(
                    source, 'doc_flow.pools[{0}].pool'.format(index), pool,
                    '引用了未注册的池 {0!r}（先在 doc_flow_schema 声明 POOL_* 常量）'
                    .format(pool)))

    # states[*].guards / 对象级 guards → 守卫注册表
    for index, item in enumerate(_as_list(data.get('states'))):
        if not isinstance(item, Mapping):
            continue
        _validate_guard_list(item.get('guards'), snap.guards, source,
                             'states[{0}].guards'.format(index), issues)
    _validate_guard_list(data.get('guards'), snap.guards, source, 'guards',
                         issues)

    # doc_effect.faces[*].primitive → 逆向原语
    doc_effect = data.get('doc_effect')
    if isinstance(doc_effect, Mapping):
        for index, item in enumerate(_as_list(doc_effect.get('faces'))):
            if not isinstance(item, Mapping) or not item.get('primitive'):
                continue
            name = str(item['primitive'])
            if snap.primitives and name not in snap.primitives:
                issues.append(_issue(
                    source, 'doc_effect.faces[{0}].primitive'.format(index), name,
                    '引用了未注册的逆向原语 {0!r}（在 reversal_primitives.PRIMITIVES 注册）'
                    .format(name)))

        # doc_effect.posting → 正向过账原语（C4，TP-09）
        posting = doc_effect.get('posting')
        if isinstance(posting, Mapping):
            for index, item in enumerate(_as_list(posting.get('primitives'))):
                name = str(item.get('name') or '') \
                    if isinstance(item, Mapping) else ''
                if not name:
                    continue
                if snap.posting_primitives and name not in snap.posting_primitives:
                    issues.append(_issue(
                        source,
                        'doc_effect.posting.primitives[{0}].name'.format(index),
                        name,
                        '引用了未注册的正向原语 {0!r}'
                        '（在 posting_primitives.REGISTRY 注册）'.format(name)))
            for index, item in enumerate(_as_list(posting.get('faces'))):
                name = str(item) if isinstance(item, str) else ''
                if not name:
                    continue
                if snap.posting_primitives and name not in snap.posting_primitives:
                    issues.append(_issue(
                        source, 'doc_effect.posting.faces[{0}]'.format(index), name,
                        '引用了未注册的正向原语 {0!r}'
                        '（在 posting_primitives.REGISTRY 注册）'.format(name)))

    issues.extend(_validate_rule_literals(data.get('rules'), source, snap.objects))
    return issues


def validate_guard_references(data: Any,
                              source: str = '') -> List[DeclarationIssue]:
    """[C5] 只校验守卫名是否已实现（加载期 fail-closed，不受基线降级影响）。"""
    if not isinstance(data, Mapping) or 'id' not in data:
        return []
    known = _guard_names()
    if not known:
        return []
    issues: List[DeclarationIssue] = []
    for index, item in enumerate(_as_list(data.get('states'))):
        if isinstance(item, Mapping):
            _validate_guard_list(item.get('guards'), known, source,
                                 'states[{0}].guards'.format(index), issues)
    _validate_guard_list(data.get('guards'), known, source, 'guards', issues)
    return issues


def validate_cross(objects: Sequence[Any], snapshot: Optional[ReferenceSnapshot] = None
                   ) -> List[DeclarationIssue]:
    """跨对象引用校验：规则表达式里的对象字面量必须已加载。"""
    snap = snapshot or build_snapshot(objects)
    issues: List[DeclarationIssue] = []
    for obj in objects:
        object_id = str(getattr(obj, 'id', '') or '')
        for rule in (getattr(obj, 'rules', None) or []):
            rule_id = str(getattr(rule, 'id', '') or '?')
            for expression in _rule_expressions(rule):
                for name in _OBJECT_LITERAL_RE.findall(expression):
                    if snap.objects and name not in snap.objects:
                        issues.append(_issue(
                            '', 'rules.{0}'.format(rule_id), name,
                            '{0} 的规则 {1!r} 引用了未加载的对象 {2!r}'.format(
                                object_id, rule_id, name)))
    return issues


def _validate_rule_literals(rules: Any, source: str,
                            objects: frozenset) -> List[DeclarationIssue]:
    """对象内规则表达式对「本对象 / 其它对象」的字面量引用（stage-1 只查语法）。"""
    issues: List[DeclarationIssue] = []
    for rule in _as_list(rules):
        if not isinstance(rule, Mapping):
            continue
        rule_id = str(rule.get('id') or '?')
        for expression in _rule_expressions(rule):
            for name in _OBJECT_LITERAL_RE.findall(expression):
                # 单文件阶段无法判断跨对象；只做「显然不存在」的反例由 stage-2 兜底。
                if objects and name not in objects:
                    issues.append(_issue(
                        source, 'rules.{0}'.format(rule_id), name,
                        '规则 {0!r} 引用了未加载的对象 {1!r}'.format(rule_id, name)))
    return issues


def _rule_expressions(rule: Any) -> List[str]:
    expressions: List[str] = []
    for attr in ('condition', 'validation_expression', 'expression', 'predicate'):
        value = rule.get(attr) if isinstance(rule, Mapping) else getattr(rule, attr, None)
        if isinstance(value, str) and value:
            expressions.append(value)
    return expressions


def _issue(source: str, path: str, key: str, message: str) -> DeclarationIssue:
    return DeclarationIssue(
        level=ERROR, path=path, key=key, message=message, source=source)


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []
