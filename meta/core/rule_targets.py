# -*- coding: utf-8 -*-
"""可编辑规则目标的唯一声明（spec §13.1 / F-13-05）。

来源适配器通过 ``links_for`` 下发 ``RuleDescriptor.links``；
配置发布服务通过 ``RULE_TARGETS`` 取得写入所需的表 / 字段契约。
前端不得再维护 ``source → 目标表`` 映射。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

RULE_TARGETS: Dict[str, Dict[str, Any]] = {
    'control_parameter_value': {
        'source': 'control_parameter',
        'table': 'control_parameter_values',
        'label': '控制参数取值',
        'key_fields': ('control_parameter_id', 'org_id', 'document_type_id',
                       'line_type_id', 'item_group_id'),
        'value_fields': ('specificity_rank', 'value', 'description'),
        'required': ('control_parameter_id', 'value'),
    },
    'line_type_assignment': {
        'source': 'line_type',
        'table': 'line_type_assignments',
        'label': '行类型确定规则',
        'key_fields': ('document_type_id', 'item_group_id'),
        'value_fields': ('specificity_rank', 'line_type_id', 'description'),
        'required': ('document_type_id', 'line_type_id'),
    },
    # [M1 2026-12-03] 合同条款触发规则（租户级；spec-rule-model-scope §9.3.2）。
    # 目录来源 contract_clause 在 M2 注册进 rule_scenarios；本项先提供写目标。
    'contract_clause_rule': {
        'source': 'contract_clause',
        'table': 'contract_clause_rules',
        'label': '合同条款规则',
        'key_fields': ('rule_key',),
        'value_fields': ('contract_type_id', 'when_json',
                         'required_clause_codes_json', 'priority', 'enabled',
                         'version', 'effective_from', 'effective_to',
                         'description'),
        'required': ('rule_key', 'when_json', 'required_clause_codes_json'),
    },
    # [spec-rule-model M4 2026-12-18] 通用决策表（聚合目标：头 + 行子表）
    'decision_table': {
        'source': 'decision_table',
        'table': 'decision_tables',
        'label': '决策表',
        'key_fields': ('code',),
        'value_fields': ('name', 'object_id', 'decision_type', 'hit_policy',
                         'version', 'effective_from', 'effective_to',
                         'description', 'previous_ids'),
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
        'value_fields': ('name', 'source_kind', 'source_table_code',
                         'source_object_id', 'source_rule_type',
                         'source_rule_key_prefix', 'version',
                         'effective_from', 'effective_to', 'owner',
                         'description', 'previous_ids'),
        'required': ('key', 'name', 'source_kind'),
        'aggregate': True,
        'child_table': 'decision_dependencies',
        'child_fk': 'decision_id',
        'children_field': 'dependencies',
        'aggregate_only': False,
    },
}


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