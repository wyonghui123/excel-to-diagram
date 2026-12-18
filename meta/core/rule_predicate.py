# -*- coding: utf-8 -*-
"""统一谓词求值器（spec-rule-model FR-001 / FR-002）。

条件只有一种语义：原子比较 + ``and / or / not`` 组合，求值输出结构化结果
（``passed`` + ``explain[]``），不感知 ``rule_type``，也不感知处置动作。

所有规则维度（审批策略 / 校验 / 状态守卫）必须共用本模块，禁止各自复制
比较逻辑；explain 每项固定为 ``field / op / expected / actual / passed``。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from meta.core.coercion import as_float, as_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OperatorSpec:
    """算子元数据唯一声明（[spec-rule-model §14.1] 符号/标签/别名/SQL 适配同源）。"""

    code: str
    symbol: str
    label: str
    aliases: Tuple[str, ...]
    sql_op: str = ''


#: 规范算子元数据（唯一真源；顺序稳定，供 catalog/别名/字段矩阵派生）。
OPERATOR_SPECS: Tuple[OperatorSpec, ...] = (
    OperatorSpec('eq', '=', '等于', ('=', '==', 'eq'), '='),
    OperatorSpec('ne', '!=', '不等于', ('!=', '<>', 'ne'), '<>'),
    OperatorSpec('gt', '>', '大于', ('>', 'gt'), '>'),
    OperatorSpec('ge', '>=', '大于等于', ('>=', 'ge', 'gte'), '>='),
    OperatorSpec('lt', '<', '小于', ('<', 'lt'), '<'),
    OperatorSpec('le', '<=', '小于等于', ('<=', 'le', 'lte'), '<='),
    OperatorSpec('in', 'IN', '在列表中', ('in',), 'IN'),
    OperatorSpec('not_in', 'NOT IN', '不在列表中', ('not_in', 'not in'), 'NOT IN'),
    OperatorSpec('between', 'BETWEEN', '介于', ('between',), 'BETWEEN'),
    OperatorSpec('is_null', 'IS NULL', '为空', ('is_null', 'is null'), 'IS NULL'),
    OperatorSpec('is_not_null', 'IS NOT NULL', '不为空',
                 ('is_not_null', 'is not null'), 'IS NOT NULL'),
    OperatorSpec('like', 'LIKE', '模糊匹配', ('like',), 'LIKE'),
    OperatorSpec('contains', 'CONTAINS', '包含', ('contains',), 'CONTAINS'),
)

#: 运算符别名 → 规范名（由 OPERATOR_SPECS 派生；兼容历史配置写法）。
OPERATOR_ALIASES: Dict[str, str] = {
    alias.lower(): spec.code
    for spec in OPERATOR_SPECS
    for alias in spec.aliases
}

#: 规范运算符集合（由别名表派生，唯一真源仍是本模块）。
OPERATORS = frozenset(OPERATOR_ALIASES.values())

#: 规范算子 → UI 符号 / 标签（展示层元数据，随 operator_catalog 下发）。
OPERATOR_SYMBOLS: Dict[str, str] = {
    spec.code: spec.symbol for spec in OPERATOR_SPECS
}
OPERATOR_LABELS: Dict[str, str] = {
    spec.code: spec.label for spec in OPERATOR_SPECS
}

#: 字段类型能力矩阵（规范算子 code；[spec-rule-model §14.1] 唯一 owner）。
FIELD_TYPE_OPERATORS: Dict[str, Tuple[str, ...]] = {
    'number': ('eq', 'ne', 'gt', 'ge', 'lt', 'le', 'in', 'not_in'),
    'date': ('eq', 'ne', 'gt', 'ge', 'lt', 'le'),
    'boolean': ('eq', 'ne'),
    'text': ('like',),
    'string': ('eq', 'ne', 'like', 'in', 'not_in'),
}

_FIELD_TYPE_GROUPS: Dict[str, Tuple[str, ...]] = {
    'number': ('integer', 'int', 'number', 'decimal', 'float'),
    'date': ('date', 'datetime', 'timestamp'),
    'boolean': ('boolean', 'bool'),
    'text': ('text',),
    'string': ('string', 'enum', 'reference'),
}

#: NULL 判断兼容集：求值/旧数据写入支持，不改变字段类型下拉矩阵。
NULL_CHECK_OPERATORS: Tuple[str, ...] = ('is_null', 'is_not_null')


def operators_for_field_type(field_type: Optional[str]) -> Tuple[str, ...]:
    """字段类型 → 允许的规范算子（未知类型明确回退 string，禁止全量 fallback）。"""
    ft = str(field_type or 'string').strip().lower()
    for group, aliases in _FIELD_TYPE_GROUPS.items():
        if ft in aliases:
            return FIELD_TYPE_OPERATORS[group]
    return FIELD_TYPE_OPERATORS['string']


def field_type_operators_map() -> Dict[str, List[str]]:
    """具体字段类型 → 规范算子（含别名分组展开，供元数据下发/前端生成）。"""
    result: Dict[str, List[str]] = {}
    for group, aliases in _FIELD_TYPE_GROUPS.items():
        ops = list(FIELD_TYPE_OPERATORS[group])
        for alias in aliases:
            result[alias] = ops
    # 未知类型回退 string 也显式声明
    for key in list(result):
        if not result[key]:
            result[key] = list(FIELD_TYPE_OPERATORS['string'])
    return result


def is_operator_allowed(field_type: Optional[str], operator: Any) -> bool:
    """校验 (field_type, operator)：先归一别名，兼容 NULL 判断。"""
    code = normalize_operator(operator)
    if code in NULL_CHECK_OPERATORS:
        return True
    return code in operators_for_field_type(field_type)


def operator_catalog() -> List[Dict[str, Any]]:
    """算子能力声明（code/symbol/label/aliases），由 OPERATOR_SPECS 派生。"""
    items: List[Dict[str, Any]] = []
    for spec in sorted(OPERATOR_SPECS, key=lambda item: item.code):
        aliases = sorted(
            alias for alias, canonical in OPERATOR_ALIASES.items()
            if canonical == spec.code)
        items.append({
            'code': spec.code,
            'symbol': spec.symbol,
            'label': spec.label,
            'aliases': aliases,
        })
    return items

#: 组合节点判定：只有带 children / conditions 的字典才是组合节点，
#: 审批条件行自带的 ``logic`` / ``group_no`` 列不参与（R2 单层 AND）。
_COMPOSITE_KEYS = ('children', 'conditions')
COMPOSITE_LOGICS = frozenset({'and', 'or', 'not'})

#: 条件校验错误码（稳定，供加载期校验与发布门禁引用）。
CONDITION_INVALID = 'RULE_CONDITION_INVALID'
OPERATOR_INVALID = 'RULE_OPERATOR_INVALID'
FACT_UNKNOWN = 'RULE_FACT_UNKNOWN'


@dataclass
class PredicateResult:
    """一次条件求值的结果；``explain`` 逐条对应叶子原子比较。

    ``context_snapshot``：本次求值注入的脱敏上下文快照（未注入为 None），
    供 explain/snapshot 输出使用，不改变 ``explain`` 每项的固定 5 键结构。
    """

    passed: bool
    explain: List[Dict[str, Any]] = field(default_factory=list)
    context_snapshot: Optional[Dict[str, Any]] = None


def normalize_operator(operator: Any) -> str:
    text = str(operator or '').strip().lower()
    return OPERATOR_ALIASES.get(text, text)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def _text(value: Any) -> str:
    return as_text(value, strip=True)


def condition_target(condition: Mapping[str, Any]) -> Any:
    """取条件期望值：value_number > value_json > value_text > value。

    前三者保留历史落库列优先级；规范 AST 使用 ``value`` 键作为兜底。
    """
    if condition.get('value_number') is not None:
        return condition.get('value_number')
    raw_json = condition.get('value_json')
    if raw_json not in (None, ''):
        try:
            return json.loads(raw_json)
        except (TypeError, ValueError):
            return raw_json
    if condition.get('value_text') is not None:
        return condition.get('value_text')
    return condition.get('value')


def resolve_fact(record: Mapping[str, Any], field_id: str,
                 context: Any = None) -> Any:
    """读取条件事实；默认 ``record.get``，``decisions.*``/``context.*`` 受控解析。

    M5 命名决策输出以 ``decisions.<key>.<field>`` 暴露：调用方可传
    ``context``（映射含 ``decision_resolver`` 或对象带同名可调用属性），
    也支持 ``record`` 已嵌套 ``{'decisions': {...}}`` 的结构。
    M9a 上下文事实以 ``context.*`` 暴露：只读 ``context['customization']``
    （或等价注入对象），不回写 record、不落库；缺失返回 None。
    不允许任意属性访问或表达式求值。
    """
    if isinstance(field_id, str) and field_id.startswith('context.'):
        from meta.core.rule_customization import resolve_context_fact
        return resolve_context_fact(context, field_id)
    if isinstance(field_id, str) and field_id.startswith('decisions.'):
        resolver = None
        if isinstance(context, Mapping):
            resolver = context.get('decision_resolver')
        elif context is not None:
            resolver = getattr(context, 'decision_resolver', None)
        if callable(resolver):
            return resolver(field_id)
        parts = field_id.split('.')
        if not isinstance(record, Mapping):
            return None
        decisions = record.get('decisions')
        if not isinstance(decisions, Mapping):
            return None
        rest = parts[1:]
        # decision_key 自身可含 '.'（如 approval.expense_threshold），
        # 以最长可匹配 key 为准，剩余路径视为输出字段路径。
        for split in range(len(rest), 0, -1):
            key = '.'.join(rest[:split])
            if key not in decisions:
                continue
            current: Any = decisions[key]
            for part in rest[split:]:
                if isinstance(current, Mapping) and part in current:
                    current = current[part]
                else:
                    return None
            return current
        return None
    return record.get(field_id)


def _eq(actual: Any, target: Any) -> bool:
    left_num, right_num = as_float(actual), as_float(target)
    if left_num is not None and right_num is not None:
        return abs(left_num - right_num) < 1e-9
    left_text, right_text = _text(actual).lower(), _text(target).lower()
    if left_text in ('true', 'false') and right_text in ('1', '0'):
        return left_text == ('true' if right_text == '1' else 'false')
    return left_text == right_text


def _as_values(target: Any) -> List[Any]:
    if isinstance(target, (list, tuple)):
        return list(target)
    return [item for item in _text(target).split(',') if item.strip()]


def _in(actual: Any, target: Any) -> bool:
    values = _as_values(target)
    actual_num = as_float(actual)
    for candidate in values:
        if actual_num is not None and as_float(candidate) is not None:
            if abs(actual_num - float(candidate)) < 1e-9:
                return True
        elif _text(candidate).lower() == _text(actual).lower():
            return True
    return False


def _between(actual: Any, target: Any) -> bool:
    bounds = _as_values(target)
    if len(bounds) < 2:
        return False
    low, high = as_float(bounds[0]), as_float(bounds[1])
    actual_num = as_float(actual)
    if None in (low, high) or actual_num is None:
        return False
    return low <= actual_num <= high


def _compare(actual: Any, target: Any, operator: str) -> bool:
    left_num, right_num = as_float(actual), as_float(target)
    if left_num is not None and right_num is not None:
        left, right = left_num, right_num
    else:
        left, right = _text(actual), _text(target)
        if not left or not right:
            return False
    if operator == 'gte':
        return left >= right
    if operator == 'gt':
        return left > right
    if operator == 'lte':
        return left <= right
    return left < right


def _is_null(actual: Any) -> bool:
    return _blank(actual) or _text(actual).lower() == 'null'


def _contains(actual: Any, target: Any) -> bool:
    """包含判定：列表按元素等值，文本按子串（大小写不敏感）。"""
    if _blank(target) or _is_null(actual):
        return False
    needle = _text(target).lower()
    if isinstance(actual, (list, tuple, set)):
        return any(_text(item).lower() == needle for item in actual)
    return needle in _text(actual).lower()


def _like(actual: Any, target: Any) -> bool:
    pattern = _text(target)
    if not pattern or _blank(actual):
        return False
    regex = ''.join(
        '.*' if char == '%' else '.' if char == '_' else re.escape(char)
        for char in pattern)
    return re.fullmatch(regex, _text(actual), flags=re.IGNORECASE | re.DOTALL) is not None


def _match_atom(actual: Any, operator: str, target: Any) -> bool:
    if operator == 'eq':
        return _eq(actual, target)
    if operator == 'ne':
        return not _eq(actual, target)
    if operator == 'in':
        return _in(actual, target)
    if operator == 'not_in':
        return not _in(actual, target)
    if operator == 'between':
        return _between(actual, target)
    if operator in ('gt', 'ge', 'gte'):
        return _compare(actual, target, 'gt' if operator == 'gt' else 'gte')
    if operator in ('lt', 'le', 'lte'):
        return _compare(actual, target, 'lt' if operator == 'lt' else 'lte')
    if operator == 'is_null':
        return _is_null(actual)
    if operator == 'is_not_null':
        return not _is_null(actual)
    if operator == 'like':
        return _like(actual, target)
    if operator == 'contains':
        return _contains(actual, target)
    return False


def _is_composite(node: Any) -> bool:
    return isinstance(node, Mapping) and any(key in node for key in _COMPOSITE_KEYS)


def evaluate(record: Mapping[str, Any], node: Any,
             context: Any = None) -> PredicateResult:
    """求值一个条件节点（原子 / 列表 / and-or-not 组合），并返回 explain。"""
    result = _evaluate_node(record, node, context)
    from meta.core.rule_customization import (
        injected_customization, masked_context_snapshot)
    injected = injected_customization(context)
    if injected is None:
        return result
    return PredicateResult(result.passed, result.explain,
                           masked_context_snapshot(injected))


def _evaluate_node(record: Mapping[str, Any], node: Any,
                   context: Any = None) -> PredicateResult:
    if node is None:
        return PredicateResult(True, [])
    if isinstance(node, (list, tuple)):
        return _evaluate_group(record, node, 'and', context)
    if not isinstance(node, Mapping):
        logger.warning('[predicate] 非法条件节点类型 %s，按不命中处理',
                       type(node).__name__)
        return PredicateResult(False, [])

    if _is_composite(node):
        raw_children = node.get('children')
        if raw_children is None:
            raw_children = node.get('conditions')
        children = list(raw_children or [])
        logic = str(node.get('logic') or node.get('op') or 'and').strip().lower()
        if logic == 'not':
            inner = _evaluate_group(record, children, 'and', context)
            return PredicateResult(not inner.passed, inner.explain)
        if logic not in ('and', 'or'):
            logger.warning('[predicate] 未知组合逻辑 %s，按不命中处理', logic)
            return PredicateResult(False, [])
        return _evaluate_group(record, children, logic, context)

    return _evaluate_atom(record, node, context)


def _evaluate_group(record: Mapping[str, Any], children: Iterable[Any],
                    logic: str, context: Any = None) -> PredicateResult:
    """组合节点：全部求值后再聚合，保证 explain 完整且顺序稳定。"""
    results = [_evaluate_node(record, child, context) for child in children]
    explain: List[Dict[str, Any]] = []
    for result in results:
        explain.extend(result.explain)
    passed = all(item.passed for item in results) if logic == 'and' else \
        any(item.passed for item in results)
    return PredicateResult(passed, explain)


def _evaluate_atom(record: Mapping[str, Any],
                   condition: Mapping[str, Any],
                   context: Any = None) -> PredicateResult:
    field_id = _text(condition.get('field_id', condition.get('field')))
    if not field_id:
        return PredicateResult(False, [])
    operator = normalize_operator(condition.get('operator', condition.get('op')))
    target = condition_target(condition)
    actual = resolve_fact(record, field_id, context)
    passed = _match_atom(actual, operator, target)
    if operator not in OPERATORS:
        logger.warning('[predicate] 未知条件操作符 %s（policy=%s field=%s），按不命中处理',
                       operator, condition.get('policy_id'), field_id)
    return PredicateResult(passed, [{
        'field': field_id,
        'op': operator,
        'expected': target,
        'actual': actual,
        'passed': passed,
    }])


def evaluate_conditions(record: Mapping[str, Any],
                        conditions: Iterable[Mapping[str, Any]],
                        context: Any = None) -> PredicateResult:
    """审批条件行列表：单层 AND（R2），全部求值以生成完整 explain。"""
    return evaluate(record, list(conditions or []), context)


def normalize_condition(node: Any) -> Any:
    """把结构化条件归一为规范 AST：``{field, op, value}`` / ``{logic, children}``。

    - 列表 -> ``{'logic': 'and', 'children': [...]}``；
    - ``field_id/field``、``operator/op``、``conditions/children`` 归一；
    - ``value_number/value_json/value_text/value`` 统一写入 ``value``；
    - 不修改原节点；非映射/列表节点抛 ``ValueError``。
    """
    if node is None:
        return None
    if isinstance(node, (list, tuple)):
        return {'logic': 'and',
                'children': [normalize_condition(child) for child in node]}
    if not isinstance(node, Mapping):
        raise ValueError('条件节点必须是映射或列表，实际 %s' % type(node).__name__)
    if _is_composite(node):
        raw_children = node.get('children')
        if raw_children is None:
            raw_children = node.get('conditions')
        if not isinstance(raw_children, (list, tuple)):
            raise ValueError('组合节点 children 必须是列表')
        logic = str(node.get('logic') or node.get('op') or 'and').strip().lower()
        return {'logic': logic,
                'children': [normalize_condition(child) for child in raw_children]}
    field_id = _text(node.get('field_id', node.get('field')))
    if not field_id:
        raise ValueError('原子条件缺少 field/field_id')
    operator = normalize_operator(node.get('operator', node.get('op')))
    return {'field': field_id, 'op': operator, 'value': condition_target(node)}


def validate_condition(node: Any,
                       allowed_fields: Any = None) -> List[Dict[str, str]]:
    """校验结构化条件节点，返回稳定错误码列表（空列表=合法）。

    错误码：
      - ``RULE_CONDITION_INVALID``：节点结构非法、组合 logic 非法/children 为空；
      - ``RULE_OPERATOR_INVALID``：运算符不在规范词表；
      - ``RULE_FACT_UNKNOWN``：``allowed_fields`` 提供且字段不在白名单。

    ``None`` 与空列表保持现有“空条件=通过”语义，不报错。
    """
    errors: List[Dict[str, str]] = []
    allowed = None if allowed_fields is None else set(allowed_fields)
    if node is None:
        return errors
    if isinstance(node, (list, tuple)):
        if not node:
            return errors
        for index, child in enumerate(node):
            errors.extend(_validate_condition_node(child, index, allowed))
        return errors
    errors.extend(_validate_condition_node(node, None, allowed))
    return errors


def _validate_condition_node(node: Any, index: Any, allowed: Any) -> List[Dict[str, str]]:
    errors: List[Dict[str, str]] = []
    where = '' if index is None else '[%s]' % index
    if not isinstance(node, Mapping):
        return [{'code': CONDITION_INVALID,
                 'message': '条件节点%s必须是映射，实际 %s' % (where, type(node).__name__)}]
    if _is_composite(node):
        raw_children = node.get('children')
        if raw_children is None:
            raw_children = node.get('conditions')
        logic = str(node.get('logic') or node.get('op') or 'and').strip().lower()
        if logic not in COMPOSITE_LOGICS:
            errors.append({
                'code': CONDITION_INVALID,
                'message': '未知组合逻辑 %r（可选 %s）' % (logic, sorted(COMPOSITE_LOGICS)),
            })
        if not isinstance(raw_children, (list, tuple)):
            errors.append({
                'code': CONDITION_INVALID,
                'message': '组合节点 children 必须是列表',
            })
            return errors
        if not raw_children:
            errors.append({
                'code': CONDITION_INVALID,
                'message': '组合节点 children 不能为空',
            })
        for child_index, child in enumerate(raw_children):
            errors.extend(_validate_condition_node(child, child_index, allowed))
        return errors
    field_id = _text(node.get('field_id', node.get('field')))
    if not field_id:
        errors.append({'code': CONDITION_INVALID,
                       'message': '原子条件缺少 field/field_id'})
    elif allowed is not None and field_id not in allowed:
        errors.append({'code': FACT_UNKNOWN,
                       'message': '字段 %r 不在事实白名单' % field_id})
    raw_operator = node.get('operator', node.get('op'))
    operator = normalize_operator(raw_operator)
    if not str(raw_operator or '').strip():
        errors.append({'code': OPERATOR_INVALID,
                       'message': '原子条件缺少 op/operator'})
    elif operator not in OPERATORS:
        errors.append({'code': OPERATOR_INVALID,
                       'message': '未知运算符 %r（可选 %s）'
                                  % (operator, sorted(OPERATORS))})
    return errors