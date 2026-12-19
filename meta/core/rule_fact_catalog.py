# -*- coding: utf-8 -*-
"""对象事实目录与算子能力声明（spec-rule-model-evolution §9.6 / FR-007 / M6）。

口径：
  - 事实来源 = BO 字段 + 系统字段 + 派生度量 + 命名决策输出（decisions.<key>.<field>）；
  - ``allowed_operators``、展示符号/标签、字段类型 → 算子能力矩阵全部以
    :mod:`meta.core.rule_predicate`（``OPERATOR_SPECS`` / ``FIELD_TYPE_OPERATORS``）
    为唯一真源；本模块仅组装事实目录，不再维护第二份算子矩阵。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set

from meta.core.models import registry
from meta.core.rule_metrics import DEFAULT_METRIC_REGISTRY
from meta.core.rule_predicate import (
    OPERATOR_LABELS,
    OPERATOR_SYMBOLS,
    OPERATORS,
    field_type_operators_map,
    operator_catalog,
    operators_for_field_type,
)

#: 事实来源 owner 词表（M9b-0 / §15.2.1）；消费者不得私造字符串来源。
FACT_SOURCE_SPECS: tuple = (
    {'id': 'object_field', 'label': '对象字段', 'extensible': False},
    {'id': 'object_field_alias', 'label': '对象字段别名', 'extensible': False},
    {'id': 'system', 'label': '系统字段', 'extensible': False},
    {'id': 'derived_metric', 'label': '派生指标', 'extensible': False},
    {'id': 'decision', 'label': '命名决策输出', 'extensible': False},
    {'id': 'context', 'label': '定制上下文', 'extensible': False},
    {'id': 'custom_field', 'label': '自定义字段', 'extensible': False},
    {'id': 'extension_provider', 'label': '扩展事实 Provider', 'extensible': True},
)
FACT_SOURCE_IDS: tuple = tuple(item['id'] for item in FACT_SOURCE_SPECS)
EXTENSIBLE_FACT_SOURCES: tuple = tuple(
    item['id'] for item in FACT_SOURCE_SPECS if item.get('extensible'))

_FACT_PROVIDERS: Dict[str, List[Callable[[str], List[Dict[str, Any]]]]] = {}


def fact_source_specs() -> List[Dict[str, Any]]:
    return [dict(item) for item in FACT_SOURCE_SPECS]


def register_fact_provider(
        source: str,
        provider: Callable[[str], List[Dict[str, Any]]]) -> None:
    """注册扩展事实 provider；只接受 owner 声明的 extensible 来源。"""
    source = str(source or '').strip()
    if source not in EXTENSIBLE_FACT_SOURCES:
        raise ValueError(
            '事实来源 %r 未在 FACT_SOURCE_SPECS 登记为 extensible' % source)
    if not callable(provider):
        raise TypeError('fact provider 必须可调用')
    providers = _FACT_PROVIDERS.setdefault(source, [])
    if provider not in providers:
        providers.append(provider)


def unregister_fact_provider(
        source: str,
        provider: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> None:
    key = str(source or '').strip()
    if provider is None:
        _FACT_PROVIDERS.pop(key, None)
        return
    providers = _FACT_PROVIDERS.get(key)
    if providers and provider in providers:
        providers.remove(provider)
        if not providers:
            _FACT_PROVIDERS.pop(key, None)


def clear_fact_providers() -> None:
    _FACT_PROVIDERS.clear()


def _provider_fact(source: str, raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return None
    field_id = str(raw.get('field_id') or '').strip()
    if not field_id:
        return None
    data_type = str(raw.get('data_type') or 'string').strip().lower()
    from meta.core.rule_custom_fields import is_supported_data_type
    if not is_supported_data_type(data_type):
        raise ValueError(
            '[RULE_CUSTOM_FIELD_TYPE_INVALID] 事实 %s 类型不受支持: %r'
            % (field_id, data_type))
    return {
        'field_id': field_id,
        'source': source,
        'data_type': data_type,
        'label': str(raw.get('label') or field_id),
        'description': str(raw.get('description') or ''),
        'nullable': bool(raw.get('nullable', True)),
        'allowed_operators': _allowed_for_type(data_type),
    }


def custom_field_facts(
        custom_fields: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    """把自定义字段元数据（CustomFieldSpec / dict）转为事实目录项。

    只有 status=active 的字段进入可引用事实；数据类型必须属于
    rule_predicate owner 的类型组，未知类型显式报错不静默回退。
    """
    from meta.core.rule_custom_fields import (
        RULE_CUSTOM_FIELD_TYPE_INVALID,
        custom_field_spec_from_mapping,
        is_supported_data_type,
    )
    from meta.core.rule_custom_fields import CustomFieldSpec

    items: List[Dict[str, Any]] = []
    for raw in custom_fields or []:
        if isinstance(raw, CustomFieldSpec):
            spec = raw
        elif isinstance(raw, Mapping):
            spec = custom_field_spec_from_mapping(raw)
        else:
            continue
        if not spec.field_id or not spec.object_id:
            continue
        if spec.status != 'active':
            continue
        if not is_supported_data_type(spec.data_type):
            raise ValueError(
                '[%s] 自定义字段 %s.%s 类型不受支持: %r'
                % (RULE_CUSTOM_FIELD_TYPE_INVALID, spec.object_id,
                   spec.field_id, spec.data_type))
        items.append({
            'field_id': spec.field_id,
            'source': 'custom_field',
            'data_type': spec.data_type,
            'label': spec.label or spec.field_id,
            'description': spec.description or '',
            'nullable': bool(spec.nullable),
            'storage_column': spec.storage_column,
            'permission_scope': spec.permission_scope,
            'allowed_operators': _allowed_for_type(spec.data_type),
        })
        for alias in spec.previous_ids:
            if not alias or alias == spec.field_id:
                continue
            items.append({
                'field_id': alias,
                'source': 'custom_field',
                'data_type': spec.data_type,
                'label': spec.label or spec.field_id,
                'description': spec.description or '',
                'nullable': bool(spec.nullable),
                'storage_column': spec.storage_column,
                'permission_scope': spec.permission_scope,
                'allowed_operators': _allowed_for_type(spec.data_type),
                'alias_of': spec.field_id,
                'deprecated': True,
            })
    return items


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
    """字段类型 → 规范算子（由 rule_predicate owner 派生，不做静默全量 fallback）。"""
    return list(operators_for_field_type(field_type))


def _field_type_of(field: Any) -> str:
    raw = getattr(field, 'field_type', None)
    if raw is None:
        raw = getattr(field, 'type', None)
    if hasattr(raw, 'value'):
        raw = raw.value
    return str(raw or 'string').strip().lower()


def context_facts() -> List[Dict[str, Any]]:
    """定制上下文事实（由 rule_customization.context_fact_specs() 派生）。

    禁止在本模块手写第二份 context.* 字段清单；类型/算子全部由
    owner 声明与 ``rule_predicate.operators_for_field_type`` 派生。
    """
    from meta.core.rule_customization import context_fact_specs

    items: List[Dict[str, Any]] = []
    for spec in context_fact_specs():
        field_id = str(spec.get('field_id') or '')
        if not field_id:
            continue
        data_type = str(spec.get('data_type') or 'string').strip().lower()
        label_key = str(spec.get('label_key') or field_id)
        items.append({
            'field_id': field_id,
            'source': 'context',
            'data_type': data_type,
            'label': '上下文 %s' % label_key,
            'description': '定制上下文事实（只读注入，不落库）',
            'nullable': bool(spec.get('nullable', True)),
            'axis': spec.get('axis'),
            'max_length': spec.get('max_length'),
            'allowed_operators': _allowed_for_type(data_type),
        })
    return items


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


def object_facts(
        object_id: str,
        decision_fields: Optional[Mapping[str, Iterable[str]]] = None,
        *,
        custom_fields: Optional[Iterable[Any]] = None,
        providers: Optional[Mapping[str, Callable[[str], List[Dict[str, Any]]]]] = None,
) -> Optional[Dict[str, Any]]:
    """单对象事实目录（字段 + 系统字段 + 派生度量 + 上下文 + 自定义字段 + 决策输出）。"""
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

    for fact in context_facts():
        if fact['field_id'] in seen:
            continue
        seen.add(fact['field_id'])
        facts.append(fact)

    for fact in custom_field_facts(custom_fields):
        if fact['field_id'] in seen:
            continue
        seen.add(fact['field_id'])
        facts.append(fact)

    active_providers: Dict[str, List[Callable[[str], List[Dict[str, Any]]]]] = {
        source: list(items) for source, items in _FACT_PROVIDERS.items()}
    for source, value in (providers or {}).items():
        extra = list(value) if isinstance(value, (list, tuple)) else [value]
        active_providers.setdefault(source, []).extend(
            item for item in extra if callable(item))
    for source, source_providers in sorted(active_providers.items()):
        if source not in EXTENSIBLE_FACT_SOURCES:
            continue
        for provider in source_providers:
            if not callable(provider):
                continue
            try:
                raw_facts = provider(object_id) or []
            except Exception:  # noqa: BLE001 - provider 失败不中断内置事实目录
                raw_facts = []
            for raw in raw_facts:
                try:
                    fact = _provider_fact(source, raw)
                except ValueError:
                    continue
                if fact is None or fact['field_id'] in seen:
                    continue
                seen.add(fact['field_id'])
                facts.append(fact)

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
        decision_fields: Optional[Mapping[str, Iterable[str]]] = None,
        *,
        custom_fields: Optional[Iterable[Any]] = None,
        providers: Optional[Mapping[str, Callable[[str], List[Dict[str, Any]]]]] = None,
) -> Set[str]:
    catalog = object_facts(
        object_id, decision_fields, custom_fields=custom_fields,
        providers=providers) or {}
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
        'context_facts': context_facts(),
        'field_type_operators': {
            key: list(value) for key, value in field_type_operators_map().items()
        },
    }
