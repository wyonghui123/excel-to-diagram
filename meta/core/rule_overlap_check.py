# -*- coding: utf-8 -*-
"""规则重叠检查（spec-rule-model M2 / FR-003）。

纯逻辑模块：不查库、不写库，供加载期校验、规则中心与模型审计工具复用。

分级结论（稳定字符串，供报告/门禁消费）：
  - ``exact``    ：条件文本归一后相等（既有 ``RULE_OVERLAP`` ERROR 口径，保持不变）；
  - ``suspect``  ：可证明存在同时满足两条规则的输入（语义疑似重叠，WARNING）；
  - ``disjoint`` ：可证明两条规则不可能同时命中（生效期不相交或约束矛盾）；
  - ``unknown``  ：表达力不足（OR/NOT/like/contains/非数值区间等），保守提示人工评审。

可判定约束：单字段 ``eq/ne/in/not_in/gt/ge/lt/le/between/is_null/is_not_null``
（数值区间与枚举集合）；组合节点仅支持 AND 扁平展开，其余保守归入 ``unknown``。
比较语义统一委托 :mod:`meta.core.rule_predicate`（不复制比较逻辑）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.condition_converter import ConditionParseError, validate_condition_text
from meta.core.coercion import as_float
from meta.core.rule_predicate import (
    evaluate,
    normalize_condition,
    normalize_operator,
)

LEVEL_EXACT = 'exact'
LEVEL_SUSPECT = 'suspect'
LEVEL_DISJOINT = 'disjoint'
LEVEL_UNKNOWN = 'unknown'

_ANALYZABLE_OPS = frozenset({
    'eq', 'ne', 'in', 'not_in',
    'gt', 'ge', 'lt', 'le', 'between',
    'is_null', 'is_not_null',
})


@dataclass(frozen=True)
class OverlapResult:
    level: str
    reason: str


def _get(rule: Any, name: str, default: Any = None) -> Any:
    if isinstance(rule, Mapping):
        return rule.get(name, default)
    return getattr(rule, name, default)


def _rule_condition(rule: Any) -> Any:
    condition = _get(rule, 'condition')
    if condition is not None:
        return condition
    conditions = _get(rule, 'conditions')
    if conditions is not None:
        return conditions
    raw_json = _get(rule, 'condition_json')
    if raw_json is None or raw_json == '':
        return None
    if isinstance(raw_json, str):
        try:
            return json.loads(raw_json)
        except (TypeError, ValueError):
            return raw_json
    return raw_json


def _rule_key(rule: Any) -> str:
    key = _get(rule, 'rule_key')
    if key:
        return str(key)
    rule_id = _get(rule, 'id', '')
    object_id = _get(rule, 'object_id')
    if object_id and rule_id:
        return '%s.%s' % (object_id, rule_id)
    return str(rule_id or '')


def _rule_type(rule: Any) -> str:
    rule_type = _get(rule, 'rule_type', '')
    return str(getattr(rule_type, 'value', rule_type) or '')


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), default=str)


def condition_signature(condition: Any) -> str:
    """条件归一签名：文本空白归一；结构化节点按规范 AST 的 canonical JSON。"""
    if condition is None:
        return 'empty'
    if isinstance(condition, str):
        text = ' '.join(condition.split())
        return 'text:' + text if text else 'empty'
    try:
        return 'ast:' + _canonical_json(normalize_condition(condition))
    except ValueError:
        return 'raw:' + repr(condition)


def _parse_condition(condition: Any) -> Tuple[List[Dict[str, Any]], bool]:
    """返回 (归一原子列表, 是否存在无法分析的片段)。"""
    if condition is None:
        return [], False
    if isinstance(condition, str):
        if not condition.strip():
            return [], False
        try:
            parsed = validate_condition_text(condition)
        except ConditionParseError:
            return [], True
        atoms = []
        for item in parsed:
            atoms.append({
                'field': str(item.get('field') or ''),
                'op': normalize_operator(item.get('op')),
                'value': item.get('value'),
            })
        return atoms, False
    try:
        normalized = normalize_condition(condition)
    except ValueError:
        return [], True
    opaque = [False]
    atoms = _flatten_ast(normalized, opaque)
    return atoms, opaque[0]


def _flatten_ast(node: Any, opaque: List[bool]) -> List[Dict[str, Any]]:
    if node is None:
        return []
    if isinstance(node, Mapping) and 'children' in node:
        logic = str(node.get('logic') or 'and').strip().lower()
        if logic != 'and':
            opaque[0] = True
            return []
        atoms: List[Dict[str, Any]] = []
        for child in node.get('children') or []:
            atoms.extend(_flatten_ast(child, opaque))
        return atoms
    if isinstance(node, Mapping) and node.get('field') and node.get('op'):
        return [{
            'field': str(node.get('field')),
            'op': normalize_operator(node.get('op')),
            'value': node.get('value'),
        }]
    opaque[0] = True
    return []


def _matches(actual: Any, atom: Mapping[str, Any]) -> bool:
    """用 rule_predicate 求值单个原子，保证与运行期比较口径一致。"""
    node = {'field': '_fact_', 'op': atom.get('op'), 'value': atom.get('value')}
    return evaluate({'_fact_': actual}, node).passed


def _values_of(target: Any) -> List[Any]:
    if isinstance(target, (list, tuple)):
        return list(target)
    text = '' if target is None else str(target)
    return [item for item in text.split(',') if item.strip()]


def _field_satisfiable(
        atoms: Sequence[Mapping[str, Any]]) -> Tuple[str, str]:
    """单字段合取约束可满足性：返回 (empty|ok|unknown, reason)。"""
    if not atoms:
        return 'ok', ''
    for atom in atoms:
        op = atom.get('op')
        if op not in _ANALYZABLE_OPS:
            return 'unknown', '包含无法分析的运算符 %s' % op
        if str(atom.get('field') or '').startswith('decisions.'):
            return 'unknown', '命名决策事实路径暂不参与静态重叠判定'

    # 1. is_null：命中 only null，需所有约束都允许 null
    if any(atom['op'] == 'is_null' for atom in atoms):
        if all(_matches(None, atom) for atom in atoms):
            return 'ok', ''
        return 'empty', 'is_null 与其他约束对空值的判定矛盾'

    # 2. eq：枚举域被收敛为单点
    eq_atoms = [atom for atom in atoms if atom['op'] == 'eq']
    if eq_atoms:
        fixed = eq_atoms[0].get('value')
        for atom in atoms:
            if not _matches(fixed, atom):
                return 'empty', 'eq 固定值 %r 与其他约束矛盾' % (fixed,)
        return 'ok', ''

    # 3. in：枚举集合里存在满足全部约束的候选
    in_atoms = [atom for atom in atoms if atom['op'] == 'in']
    if in_atoms:
        candidate_lists = [_values_of(atom.get('value')) for atom in in_atoms]
        candidates = min(candidate_lists, key=len)
        for candidate in candidates:
            if all(_matches(candidate, atom) for atom in atoms):
                return 'ok', ''
        return 'empty', '枚举候选集合与其余约束交集为空'

    # 4. 数值区间
    lower: List[Tuple[float, bool]] = []
    upper: List[Tuple[float, bool]] = []
    for atom in atoms:
        op = atom['op']
        if op in ('gt', 'ge', 'lt', 'le'):
            bound = as_float(atom.get('value'))
            if bound is None:
                return 'unknown', '区间比较值非数值：%r' % (atom.get('value'),)
            inclusive = op == 'ge' if op in ('gt', 'ge') else op == 'le'
            if op in ('gt', 'ge'):
                lower.append((bound, inclusive))
            else:
                upper.append((bound, inclusive))
        elif op == 'between':
            bounds = _values_of(atom.get('value'))
            if len(bounds) < 2:
                return 'unknown', 'between 边界不足两个值'
            low, high = as_float(bounds[0]), as_float(bounds[1])
            if low is None or high is None:
                return 'unknown', 'between 边界非数值：%r' % (bounds[:2],)
            lower.append((low, True))
            upper.append((high, True))

    if not lower and not upper:
        return 'ok', ''

    low_value = max(item[0] for item in lower) if lower else None
    high_value = min(item[0] for item in upper) if upper else None
    low_inclusive = False
    high_inclusive = False
    if lower:
        tight = [inc for value, inc in lower if value == low_value]
        low_inclusive = all(tight)
    if upper:
        tight = [inc for value, inc in upper if value == high_value]
        high_inclusive = all(tight)

    if low_value is not None and high_value is not None:
        if low_value > high_value:
            return 'empty', '区间上下界矛盾（%s > %s）' % (low_value, high_value)
        if low_value == high_value:
            if not (low_inclusive and high_inclusive):
                return 'empty', '区间退化为不包含端点'
            if all(_matches(low_value, atom) for atom in atoms):
                return 'ok', ''
            return 'empty', '区间唯一取值 %s 被其他约束排除' % low_value
    # 非退化区间（或半开区间）在实数域上无法被有限个 ne/not_in 排空
    return 'ok', ''


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _effective_range(rule: Any) -> Tuple[Optional[date], Optional[date]]:
    start = _parse_date(_get(rule, 'effective_from'))
    end = _parse_date(_get(rule, 'effective_to'))
    return start, end


def _ranges_disjoint(rule_a: Any, rule_b: Any) -> Optional[str]:
    a_start, a_end = _effective_range(rule_a)
    b_start, b_end = _effective_range(rule_b)
    if a_end is not None and b_start is not None and a_end < b_start:
        return '生效期不相交（%s 早于 %s）' % (a_end, b_start)
    if b_end is not None and a_start is not None and b_end < a_start:
        return '生效期不相交（%s 早于 %s）' % (b_end, a_start)
    return None


def analyze_overlap(rule_a: Any, rule_b: Any) -> OverlapResult:
    """判定两条规则条件/生效期是否可能同时命中。"""
    condition_a = _rule_condition(rule_a)
    condition_b = _rule_condition(rule_b)

    # 1. 生效期不相交 → 可直接证明不重叠（优先于条件文本相等）
    reason = _ranges_disjoint(rule_a, rule_b)
    if reason:
        return OverlapResult(LEVEL_DISJOINT, reason)

    # 2. exact：沿用既有文本归一相等口径
    if condition_signature(condition_a) == condition_signature(condition_b):
        return OverlapResult(LEVEL_EXACT, '条件归一后相等')

    atoms_a, opaque_a = _parse_condition(condition_a)
    atoms_b, opaque_b = _parse_condition(condition_b)

    by_field: Dict[str, List[Dict[str, Any]]] = {}
    for atom in atoms_a + atoms_b:
        by_field.setdefault(atom['field'], []).append(atom)

    unknown_reason = None
    for field_id, atoms in by_field.items():
        verdict, why = _field_satisfiable(atoms)
        if verdict == 'empty':
            return OverlapResult(
                LEVEL_DISJOINT, '字段 %s 约束矛盾：%s' % (field_id, why))
        if verdict == 'unknown' and unknown_reason is None:
            unknown_reason = '字段 %s 无法判定：%s' % (field_id, why)

    if unknown_reason:
        return OverlapResult(LEVEL_UNKNOWN, unknown_reason)
    if opaque_a or opaque_b:
        return OverlapResult(LEVEL_UNKNOWN, '条件包含无法静态判定的片段（OR/NOT/like 等）')
    return OverlapResult(LEVEL_SUSPECT, '约束可同时满足，存在语义重叠可能')


def find_overlaps(
        rules: Iterable[Any],
        rule_type: Optional[str] = None,
        levels: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """两两分析规则，返回重叠报告列表。

    ``rule_type`` 提供时仅比较同类型规则；``levels`` 提供时仅保留指定级别。
    默认返回 ``exact / suspect / unknown``（不返回可证明不重叠的 pair）。
    """
    wanted = set(levels) if levels is not None else {
        LEVEL_EXACT, LEVEL_SUSPECT, LEVEL_UNKNOWN}
    rule_list = list(rules)
    reports: List[Dict[str, Any]] = []
    for index, rule_a in enumerate(rule_list):
        type_a = _rule_type(rule_a)
        for rule_b in rule_list[index + 1:]:
            if rule_type is not None and (type_a != rule_type
                                          or _rule_type(rule_b) != rule_type):
                continue
            if type_a != _rule_type(rule_b):
                continue
            result = analyze_overlap(rule_a, rule_b)
            if result.level not in wanted:
                continue
            reports.append({
                'rule_key': _rule_key(rule_a),
                'other_rule_key': _rule_key(rule_b),
                'pair': [_rule_key(rule_a), _rule_key(rule_b)],
                'rule_type': type_a,
                'level': result.level,
                'reason': result.reason,
            })
    return reports
