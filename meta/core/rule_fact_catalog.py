# -*- coding: utf-8 -*-
"""对象事实目录与算子能力声明（spec-rule-model-evolution §9.6 / FR-007 / M6）。

口径：
  - 事实来源 = BO 字段 + 系统字段 + 派生度量 + 命名决策输出（decisions.<key>.<field>）；
  - ``allowed_operators`` 以 :mod:`meta.core.rule_predicate` 的规范算子为唯一真源；
  - 字段类型 → 算子矩阵复用 :func:`meta.core.condition_parser.allowed_operators_for`
    （前端条件构建器只保留 UI 符号映射，不再手抄白名单）。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Set

from meta.core.condition_parser import (
    OPERATORS_BY_FIELD_TYPE,
    allowed_operators_for,
)
from meta.core.models import registry
from meta.core.rule_metrics import DEFAULT_METRIC_REGISTRY
from meta.core.rule_predicate import (
    OPERATOR_ALIASES,
    OPERATORS,
    normalize_operator,
)

#: 规范算子 → UI 符号（仅展示层映射）
OPERATOR_SYMBOLS: Dict[str, str] = {
    'eq': '=',
    'ne': '!=',
    'gt': '>',
    'ge': '>=',
    'lt': '<',
    'le': '<=',
    'in': 'IN',
    'not_in': 'NOT IN',
    'between': 'BETWEEN',
    'is_null': 'IS NULL',
    'is_not_null': 'IS NOT NULL',
    'like': 'LIKE',
    'contains': 'CONTAINS',
}

OPERATOR_LABELS: Dict[str, str] = {
    'eq': '等于',
    'ne': '不等于',
    'gt': '大于',
    'ge': '大于等于',
    'lt': '小于',
    'le': '小于等于',
    'in': '在列表中',
    'not_in': '不在列表中',
    'between': '介于',
    'is_null': '为空',
    'is_not_null': '不为空',
    'like': '模糊匹配',
    'contains': '包含',
}

_SYSTEM_FACT_FIELDS: Dict[str, Dict[str, Any]] = {
    'id': {'data_type': 'integer', 'label': 'ID'},
    'created_at': {'data_type': 'date', 'label': '创建时间'},
    'updated_at': {'data_type': 'date', 'label': '更新时间'},
    'created_by': {'data_type': 'string', 'label': '创建人'},
    'updated_by': {'data_type': 'string', 'label': '更新人'},
    'deleted_at': {'data_type': 'date', 'label': '删除时间'},
    'version': {'data_type': 'integer', 'label': '版本'},
    'tenant_id': {'data_type': 'integer', 'label': '租户'},
}


def allowed_operators() -> List[str]:
    """规范算子封闭词表（来自 rule_predicate.OPERATORS）。"""
    return sorted(OPERATORS)


def _allowed_for_type(field_type: str) -> List[str]:
    """字段类型矩阵符号 → 规范算子代码（去重保序，封闭于 OPERATORS）。"""
    result: List[str] = []
    seen: Set[str] = set()
    for raw in allowed_operators_for(field_type):
        code = normalize_operator(raw)
        if code in OPERATORS and code not in seen:
            seen.add(code)
            result.append(code)
    return result or allowed_operators()


def operator_catalog() -> List[Dict[str, Any]]:
    """算子能力声明（code / symbol / label / aliases），供前端渲染与别名归一。"""
    items: List[Dict[str, Any]] = []
    for code in allowed_operators():
        aliases = sorted(
            alias for alias, canonical in OPERATOR_ALIASES.items()
            if canonical == code)
        items.append({
            'code': code,
            'symbol': OPERATOR_SYMBOLS.get(code, code),
            'label': OPERATOR_LABELS.get(code, code),
            'aliases': aliases,
        })
    return items


def _field_type_of(field: Any) -> str:
    raw = getattr(field, 'field_type', None)
    if raw is None:
        raw = getattr(field, 'type', None)
    if hasattr(raw, 'value'):
        raw = raw.value
    return str(raw or 'string').strip().lower()


def _field_fact(field: Any) -> Optional[Dict[str, Any]]:
    field_id = getattr(field, 'db_column', None) or getattr(field, 'id', None)
    if not field_id:
        return None
    field_id = str(field_id)
    field_type = _field_type_of(field)
    return {
        'field_id': field_id,
        'source': 'object_field',
        'data_type': field_type,
        'label': str(getattr(field, 'name', None) or field_id),
        'description': str(getattr(field, 'description', None) or ''),
        'nullable': bool(getattr(field, 'nullable', True)),
        'allowed_operators': _allowed_for_type(field_type),
    }


def object_facts(object_id: str,
                 decision_fields: Optional[Mapping[str, Iterable[str]]] = None
                 ) -> Optional[Dict[str, Any]]:
    """单对象事实目录（字段 + 系统字段 + 派生度量 + 命名决策输出）。"""
    meta_object = registry.get(str(object_id or ''))
    if meta_object is None:
        return None
    facts: List[Dict[str, Any]] = []
    seen: Set[str] = set()

    for field in (getattr(meta_object, 'fields', None) or []):
        fact = _field_fact(field)
        if fact is None or fact['field_id'] in seen:
            continue
        seen.add(fact['field_id'])
        facts.append(fact)
        field_id_alias = getattr(field, 'id', None)
        if field_id_alias and str(field_id_alias) not in seen and \
                str(field_id_alias) != fact['field_id']:
            alias_fact = dict(fact)
            alias_fact['field_id'] = str(field_id_alias)
            alias_fact['source'] = 'object_field_alias'
            seen.add(alias_fact['field_id'])
            facts.append(alias_fact)

    for field_id, meta in _SYSTEM_FACT_FIELDS.items():
        if field_id in seen:
            continue
        seen.add(field_id)
        facts.append({
            'field_id': field_id,
            'source': 'system',
            'data_type': meta['data_type'],
            'label': meta['label'],
            'description': '系统字段',
            'nullable': True,
            'allowed_operators': _allowed_for_type(meta['data_type']),
        })

    try:
        metric_defs = DEFAULT_METRIC_REGISTRY.definitions(str(object_id))
    except Exception:  # noqa: BLE001
        metric_defs = []
    for definition in metric_defs:
        code = str(getattr(definition, 'code', '') or '')
        if not code or code in seen:
            continue
        seen.add(code)
        value_type = str(getattr(definition, 'value_type', '') or 'number').lower()
        facts.append({
            'field_id': code,
            'source': 'derived_metric',
            'data_type': value_type,
            'label': str(getattr(definition, 'label', None) or code),
            'description': str(getattr(definition, 'description', '') or ''),
            'formula': str(getattr(definition, 'formula', '') or ''),
            'nullable': True,
            'allowed_operators': _allowed_for_type(value_type),
        })

    for key, fields in sorted((decision_fields or {}).items()):
        for field_id in sorted(fields or ()):
            fact_id = 'decisions.%s.%s' % (key, field_id)
            if fact_id in seen:
                continue
            seen.add(fact_id)
            facts.append({
                'field_id': fact_id,
                'source': 'decision',
                'decision_key': key,
                'data_type': 'any',
                'label': '决策输出 %s.%s' % (key, field_id),
                'description': '命名决策受控事实路径',
                'nullable': True,
                'allowed_operators': allowed_operators(),
            })

    return {
        'object_id': str(object_id),
        'label': str(getattr(meta_object, 'name', None) or object_id),
        'facts': facts,
        'fact_count': len(facts),
    }


def allowed_facts_for_object(
        object_id: str,
        decision_fields: Optional[Mapping[str, Iterable[str]]] = None
) -> Set[str]:
    catalog = object_facts(object_id, decision_fields) or {}
    return {item['field_id'] for item in catalog.get('facts') or []}


def atom_catalog() -> List[Dict[str, Any]]:
    """安全谓词原子声明（owner: meta.core.rule_atoms）。"""
    from meta.core.rule_atoms import ATOM_SPECS
    return [dict(item) for item in ATOM_SPECS]


def operators_payload() -> Dict[str, Any]:
    """前端条件构建器所需的算子/原子声明（白名单 + UI 符号 + 字段类型矩阵）。"""
    return {
        'allowed_operators': allowed_operators(),
        'operators': operator_catalog(),
        'atoms': atom_catalog(),
        'field_type_operators': {
            key: list(value) for key, value in OPERATORS_BY_FIELD_TYPE.items()
        },
    }
