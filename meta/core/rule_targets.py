# -*- coding: utf-8 -*-
"""可编辑规则目标的唯一声明（spec §13.1 / F-13-05）。

来源适配器通过 ``links_for`` 下发 ``RuleDescriptor.links``；
配置发布服务通过 ``RULE_TARGETS`` 取得写入所需的表 / 字段契约。
前端不得再维护 ``source → 目标表`` 映射。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from meta.core.schema_metadata import (
    business_value_fields,
    derive_rule_target_fields,
)

#: 决策表/命名决策发布目标 → schema 元数据映射（[spec-rule-model §14.3]）
_DECISION_SCHEMA_TARGETS: Dict[str, Tuple[str, str]] = {
    'decision_table': ('decision_table', 'code'),
    'decision_definition': ('decision_definition', 'key'),
    'decision_variant': ('decision_variant', 'code'),
}

RULE_TARGETS: Dict[str, Dict[str, Any]] = {
    'control_parameter_value': {
        'source': 'control_parameter',
        'table': 'control_parameter_values',
        'schema': 'control_parameter_value',
        'label': '控制参数取值',
        'key_fields': (),
        'value_fields': (),
        'required': (),
    },
    'line_type_assignment': {
        'source': 'line_type',
        'table': 'line_type_assignments',
        'schema': 'line_type_assignment',
        'label': '行类型确定规则',
        'key_fields': (),
        'value_fields': (),
        'required': (),
    },
    # [M1 2026-12-03] 合同条款触发规则（租户级；spec-rule-model-scope §9.3.2）。
    # 目录来源 contract_clause 在 M2 注册进 rule_scenarios；本项先提供写目标。
    'contract_clause_rule': {
        'source': 'contract_clause',
        'table': 'contract_clause_rules',
        'schema': 'contract_clause_rule',
        'label': '合同条款规则',
        'key_fields': (),
        'value_fields': (),
        'required': (),
    },
    # [spec-rule-model M4 2026-12-18] 通用决策表（聚合目标：头 + 行子表）
    'decision_table': {
        'source': 'decision_table',
        'table': 'decision_tables',
        'label': '决策表',
        'key_fields': ('code',),
        'schema': 'decision_table',
        'natural_key': 'code',
        'value_fields': (),  # 由 schema 元数据在模块末尾派生
        'required': ('code', 'name', 'object_id', 'decision_type'),
        'aggregate': True,
        'child_table': 'decision_table_entries',
        'child_fk': 'table_id',
        'children_field': 'entries',
        'aggregate_only': False,
    },
    # [spec-rule-model M5 2026-12-18] 命名决策定义（聚合目标：头 + 依赖子表）
    'decision_definition': {
        'source': 'decision_definition',
        'table': 'decision_definitions',
        'label': '命名决策定义',
        'key_fields': ('key',),
        'schema': 'decision_definition',
        'natural_key': 'key',
        'value_fields': (),  # 由 schema 元数据在模块末尾派生
        'required': ('key', 'name', 'source_kind'),
        'aggregate': True,
        'child_table': 'decision_dependencies',
        'child_fk': 'decision_id',
        'children_field': 'dependencies',
        'aggregate_only': False,
    },
    # [spec-rule-model M9a-2 2026-12-18] 决策变体（上下文定制路由）
    'decision_variant': {
        'source': 'decision_variant',
        'table': 'decision_variants',
        'label': '决策变体',
        'key_fields': ('code',),
        'schema': 'decision_variant',
        'natural_key': 'code',
        'value_fields': (),  # 由 schema 元数据在模块末尾派生
        'required': ('code', 'name', 'target_type', 'base_key',
                     'variant_key'),
        'aggregate': False,
    },
}


# [spec-rule-model §14.3] 业务字段由 schema 元数据派生（不再手工维护第二份列表）
for _target, (_schema, _natural_key) in _DECISION_SCHEMA_TARGETS.items():
    RULE_TARGETS[_target]['value_fields'] = business_value_fields(
        _schema, natural_key=_natural_key)

# [spec-layered §13.3 #2 / CD-4] 遗留目标也切到 schema 元数据派生：
# key/value/required 全部来自 schema semantics.rule_target + 字段/审计元数据，
# 不在 rule_targets.py 另抄字段清单。
for _target, _spec in RULE_TARGETS.items():
    if _spec.get('value_fields') or _spec.get('source') not in (
            'control_parameter', 'line_type', 'contract_clause'):
        continue
    _derived = derive_rule_target_fields(str(_spec.get('schema') or ''))
    if not _derived:
        raise RuntimeError(
            'RULE_TARGETS 目标 %s 缺少 schema semantics.rule_target 声明'
            % _target)
    _spec['key_fields'] = _derived['key_fields']
    _spec['value_fields'] = _derived['value_fields']
    _spec['required'] = _derived['required']


def target_for_source(source: str) -> Optional[str]:
    for target, spec in RULE_TARGETS.items():
        if spec.get('source') == source:
            return target
    return None


def target_for_rule_key(rule_key: str) -> Optional[str]:
    """目录 rule_key 前缀 → 可写目标（数据驱动反查，避免前端维护映射）。

    未知来源（含 ``doc_flow``）返回 None：``doc_flow_rule.rule_id`` 是主键且
    ``status`` 仅取 ``active`` / ``deprecated``，零 DDL 约束下没有草稿承载位，
    因此单据流规则不开放配置写操作。
    """
    prefix = str(rule_key or '').split(':', 1)[0]
    for target, spec in RULE_TARGETS.items():
        if spec.get('source') == prefix:
            return target
    return None


def links_for(source: str,
              status: str = 'active') -> Optional[Dict[str, Dict[str, str]]]:
    """可编辑来源：``edit`` 恒下发；草稿态额外下发 ``publish`` / ``rollback``。"""
    target = target_for_source(source)
    if not target:
        return None
    links = {'edit': {'target': target}}
    if status == 'draft':
        links['publish'] = {'target': target}
        links['rollback'] = {'target': target}
    return links