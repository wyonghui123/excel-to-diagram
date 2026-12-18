# -*- coding: utf-8 -*-
"""审批策略条件语义（spec-rule-model §13.1 / M7c）。

- ``all``（默认）：所有条件行按现有 ``group_no ASC, id ASC`` 顺序 AND；
- ``any_group``：一层 OR-of-AND（组内 AND，组间 OR），无任意嵌套/NOT；
- 求值统一复用 :func:`meta.core.rule_predicate.evaluate`，不实现第二套求值器。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from meta.core.rule_customization import (
    CustomizationContext,
    matches_scope,
    specificity_key,
)
from meta.core.rule_hit_policy import sort_key as hit_sort_key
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


# ----------------------------------------------------------------------
# M9a-4：审批策略 legacy 列 → rule_customization 作用域/排序唯一适配器
# ----------------------------------------------------------------------
def approval_policy_scope(policy: Any) -> Dict[str, Any]:
    """审批策略行 → ``rule_customization`` 作用域映射（唯一 legacy 适配器）。

    现有审批策略表仅有 scope_bo/trigger_action 过滤，无作用域轴列 ⇒ 默认全通配；
    行上若存在 ``scope_*``（或轴同名）列则透传，与变体解析共用同一匹配/特异性算法。
    """
    from meta.core.rule_customization import AXIS_SPECS

    row = policy if isinstance(policy, Mapping) else {}
    scope: Dict[str, Any] = {}
    for spec in AXIS_SPECS:
        value = row.get(spec.scope_column)
        if value is None:
            value = row.get(spec.axis)
        scope[spec.scope_column] = value
    return scope


def approval_policy_matches(policy: Any, customization: Any) -> bool:
    """审批策略作用域是否命中当前上下文（委托 matches_scope）。"""
    return matches_scope(approval_policy_scope(policy), customization)


def approval_policy_sort_key(policy: Any) -> Tuple[Any, ...]:
    """审批策略排序键：特异性 DESC → priority/effective_from/id DESC（共用 owner）。"""
    row = policy if isinstance(policy, Mapping) else {}
    return (specificity_key(approval_policy_scope(row)), hit_sort_key(dict(row)))


def approval_customization_context(
        record: Any, *, injected: Any = None, effective_at: Any = None,
        tenant_id: Any = None) -> CustomizationContext:
    """构建审批求值用 ``CustomizationContext``（legacy 适配唯一入口）。

    - 轴值缺省取记录字段（``org_id``/``document_type`` 或 ``document_type_id``/
      ``role_code``），``injected`` 只覆盖非空轴值；
    - ``tenant_id`` 来自显式参数/记录/会话，禁止由 injected 请求体覆盖；
    - ``effective_at`` 缺省取当前时间，显式注入可复现历史解析。
    """
    if isinstance(injected, CustomizationContext):
        return injected
    from meta.core.tenant_context import current_tenant_id

    row = record if isinstance(record, Mapping) else {}
    source: Dict[str, Any] = {
        'org_id': row.get('org_id'),
        'document_type': row.get('document_type') or row.get('document_type_id'),
        'role_code': row.get('role_code'),
        'item_group_id': row.get('item_group_id'),
        'line_type_id': row.get('line_type_id'),
    }
    if isinstance(injected, Mapping):
        for axis in ('org_id', 'document_type', 'role_code',
                     'item_group_id', 'line_type_id'):
            value = injected.get(axis)
            if value is not None and not (
                    isinstance(value, str) and not value.strip()):
                source[axis] = value
        if injected.get('effective_at') is not None:
            effective_at = injected.get('effective_at')

    resolved_tenant = tenant_id
    if resolved_tenant is None:
        resolved_tenant = row.get('tenant_id')
    if resolved_tenant is None:
        resolved_tenant = current_tenant_id()
    return CustomizationContext.from_context(
        source, tenant_id=resolved_tenant, effective_at=effective_at)


def approval_effective_time(customization: Any,
                            fallback: Optional[datetime] = None) -> datetime:
    """取审批生效窗口比较时间（aware 统一降为 naive，与既有 ``_parse_dt`` 对齐）。"""
    value = getattr(customization, 'effective_at', None)
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    return fallback or datetime.now()
