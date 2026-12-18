# -*- coding: utf-8 -*-
"""审批策略条件语义（spec-rule-model §13.1 / M7c）。

- ``all``（默认）：所有条件行按现有 ``group_no ASC, id ASC`` 顺序 AND；
- ``any_group``：一层 OR-of-AND（组内 AND，组间 OR），无任意嵌套/NOT；
- 求值统一复用 :func:`meta.core.rule_predicate.evaluate`，不实现第二套求值器。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from meta.core.rule_predicate import PredicateResult, evaluate

CONDITION_MODES: Tuple[str, ...] = ('all', 'any_group')
DEFAULT_CONDITION_MODE = 'all'
APPROVAL_CONDITION_MODE_INVALID = 'APPROVAL_CONDITION_MODE_INVALID'
APPROVAL_CONDITION_LOGIC_INVALID = 'APPROVAL_CONDITION_LOGIC_INVALID'
APPROVAL_CONDITION_GROUP_INVALID = 'APPROVAL_CONDITION_GROUP_INVALID'


def normalize_condition_mode(value: Any, *, default: str = DEFAULT_CONDITION_MODE,
                             strict: bool = True) -> str:
    if value is None or str(value).strip() == '':
        return default
    mode = str(value).strip().lower()
    if mode in CONDITION_MODES:
        return mode
    if strict:
        raise ValueError('[%s] condition_mode 必须是 %s，实际 %r'
                         % (APPROVAL_CONDITION_MODE_INVALID,
                            '/'.join(CONDITION_MODES), value))
    return default


def _leaf(condition: Mapping[str, Any]) -> Dict[str, Any]:
    # 只透传求值所需字段，避免落库行 logic/group_no 被误认作组合节点
    return {
        'field_id': condition.get('field_id', condition.get('field')),
        'operator': condition.get('operator', condition.get('op')),
        'value_text': condition.get('value_text'),
        'value_number': condition.get('value_number'),
        'value_json': condition.get('value_json'),
        'value': condition.get('value'),
    }


def group_conditions(
        conditions: Iterable[Mapping[str, Any]]) -> List[Tuple[int, List[Mapping[str, Any]]]]:
    """按 group_no 分组（正整数，稳定排序；保留组内原始顺序）。"""
    groups: Dict[int, List[Mapping[str, Any]]] = {}
    for row in conditions or []:
        raw = row.get('group_no', 1)
        try:
            group_no = int(raw if raw is not None else 1)
        except (TypeError, ValueError):
            group_no = -1
        if group_no < 1:
            group_no = -1  # 非法分组交给配置期拒绝；运行期兜底为单组
        groups.setdefault(group_no, []).append(row)
    if -1 in groups:
        merged = groups.pop(-1)
        groups.setdefault(1, []).extend(merged)
    return [(key, groups[key]) for key in sorted(groups)]


def condition_groups_snapshot(
        conditions: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for group_no, rows in group_conditions(conditions):
        result.append({
            'group_no': group_no,
            'condition_ids': [row.get('id') for row in rows],
        })
    return result


def build_approval_condition_ast(
        conditions: Iterable[Mapping[str, Any]],
        mode: Any = DEFAULT_CONDITION_MODE) -> Dict[str, Any]:
    effective_mode = normalize_condition_mode(mode, strict=False)
    rows = list(conditions or [])
    if not rows:
        return {'logic': 'and', 'children': []}
    if effective_mode == 'all':
        return {'logic': 'and', 'children': [_leaf(row) for row in rows]}
    children = []
    for _group_no, group_rows in group_conditions(rows):
        children.append({
            'logic': 'and',
            'children': [_leaf(row) for row in group_rows],
        })
    return {'logic': 'or', 'children': children}


def evaluate_approval_conditions(
        record: Mapping[str, Any],
        conditions: Iterable[Mapping[str, Any]],
        mode: Any = DEFAULT_CONDITION_MODE,
        context: Any = None) -> PredicateResult:
    ast = build_approval_condition_ast(conditions, mode)
    return evaluate(record, ast, context=context)
