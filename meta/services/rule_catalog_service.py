# -*- coding: utf-8 -*-
"""规则中心目录服务（FR-014 / P1 只读）。

职责：把 6 类异构规则来源归一成同一 ``RuleDescriptor``，供规则中心列表与详情消费。
本模块只读：不做任何规则解析、写入或发布（试算见 IF-008，发布见 FR-018）。

来源与接入状态：
    bo_yaml / validation   YAML ``MetaRule``（经 RuleProvider 读取）
    control_parameter      control_parameter_defs + values
    line_type              line_type_assignments
    doc_flow               doc_flow_rule（DB 载体）
    approval               BO ``approval`` 声明
    state_machine/numbering 暂无统一读取入口 → 返回 not_instrumented，不伪造数据
"""
from __future__ import annotations

import hashlib
import logging
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

import yaml

from meta.core.rule_keys import (
    NOT_INSTRUMENTED_SOURCES,
    RULE_SOURCES,
    RULE_TYPES,
    approval_key,
    bo_yaml_key,
    control_parameter_key,
    doc_flow_key,
    line_type_key,
    numbering_key,
    sourcing_key,
)
from meta.core.rule_type_registry import get_rule_type_spec
from meta.core.rule_trace_service import TRACE_SCENARIOS
from meta.core.rule_scenarios import SCENARIO_FACTOR_KEYS, SOURCE_CARRIERS
from meta.core.rule_targets import links_for
from meta.core.notification_contract import (
    DEDUPE_MODE_LABELS,
    DEDUPE_MODES,
    DELIVERY_CHANNELS,
    EVENT_OPTIONS,
    RECIPIENT_KIND_LABELS,
    RECIPIENT_KINDS,
)

logger = logging.getLogger(__name__)

# 来源枚举唯一事实源在 meta/core/rule_keys.py（spec §13.2）
SOURCES = RULE_SOURCES

# 暂无统一只读入口的来源：目录如实标记，不编造空结果冒充「已覆盖」。
NOT_INSTRUMENTED = NOT_INSTRUMENTED_SOURCES

# 视图元数据中允许引用的动作 / widget 类型（封闭枚举，YAML 不能引入新类型）
ACTIONS = ('detail', 'edit', 'view_source', 'simulate', 'copy_key', 'publish', 'rollback', 'rerun')
# [规则中心 UI 下沉 2026-11-17] 需要写路径 / 试算的能力动作：由后端口径派生 tab.p2，
# 前端不再硬编码动作清单。
P2_ACTIONS = ('edit', 'publish', 'rollback', 'simulate', 'view_source')
WIDGETS = ('code', 'factor_matrix', 'source_snippet', 'audit_log')
# [规则模型 M7-3 2026-11-12] holds：挂起列表页签（数据来自 /api/holds，不进 list_rules）
TAB_KINDS = ('table', 'simulate', 'health', 'rule_trace', 'holds', 'approval_policy')
FILTER_KEYS = (
    'keyword', 'domain', 'rule_type', 'source', 'configurable', 'status',
    'document_type', 'line_type', 'item_group', 'source_bo', 'target_bo',
    'scope_bo', 'severity', 'enabled',
)

# 静态封闭值域（owner=本模块）；动态筛选项（source/rule_type/domain）由服务端派生，
# YAML 只允许写静态项，写动态项视为手写第二份业务枚举（spec §13.4）。
STATIC_FILTER_OPTIONS = {
    'status': ('active', 'inactive', 'draft'),
    'severity': ('error', 'warning', 'info'),
    'enabled': ('true', 'false'),
    'configurable': ('true', 'false'),
}
DERIVED_FILTER_OPTIONS = ('source', 'rule_type', 'domain')

SUPPORTED_VIEW_VERSION = 2

_SCHEMA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')
VIEW_CONFIG_PATH = os.path.join(_SCHEMA_DIR, 'rule_center_view.yaml')


class RuleCatalogError(ValueError):
    """视图元数据非法或来源读取失败。"""


class RuleFilterError(RuleCatalogError):
    """请求期筛选值不在声明值域内（API 层转 400）。"""


def _enum(value: Any) -> Any:
    return getattr(value, 'value', value)


def _dimension_value(item: Dict[str, Any], key: str) -> Any:
    """维度取值：顶层 → factors → detail；兼容 ``<key>`` 与 ``<key>_id``。"""
    for source in (item, item.get('factors') or {}, item.get('detail') or {}):
        for candidate in (key, f'{key}_id'):
            value = source.get(candidate)
            if value not in (None, ''):
                return value
    return None


def _meta_db():
    from meta.core.db_path import get_meta_db_path
    from meta.core.datasource import get_data_source
    return get_data_source('sqlite', database=get_meta_db_path())


def _query(data_source, sql: str, table: Optional[str] = None) -> List[Dict[str, Any]]:
    params: List[Any] = []
    if table:
        from meta.core.tenant_sql_guard import apply_tenant_scope
        sql, params = apply_tenant_scope(
            sql, params, table, data_source=data_source)
    try:
        if params:
            return list(data_source.query(sql, params) or [])
        return list(data_source.query(sql) or [])
    except Exception as exc:  # noqa: BLE001 - 单来源失败不影响其它来源
        logger.warning('[rule_catalog] 查询失败 %s: %s', sql, exc)
        raise RuleCatalogError(str(exc)) from exc


def _scoped_query_with_params(data_source, sql: str,
                       params: List[Any]) -> List[Dict[str, Any]]:
    try:
        return list(data_source.query(sql, list(params)) or [])
    except Exception as exc:  # noqa: BLE001 - 单来源失败不影响其它来源
        logger.warning('[rule_catalog] 查询失败 %s: %s', sql, exc)
        raise RuleCatalogError(str(exc)) from exc


def _shared_scope_clause(data_source, table: str):
    """参数域口径：本租户 + 租户 1 模板行（与 ControlParameterResolver 一致）。"""
    from meta.core.tenant_context import current_tenant_id
    from meta.core.tenant_sql_guard import has_tenant_column
    if not has_tenant_column(data_source, table):
        return '', []
    tenant_id = int(current_tenant_id())
    if tenant_id == 1:
        return 'tenant_id = ?', [1]
    return 'tenant_id IN (?, ?)', [tenant_id, 1]


def _descriptor(
    source: str,
    rule_key: str,
    name: str,
    rule_type: str = '',
    scope_bo: str = '',
    factors: Optional[Dict[str, Any]] = None,
    configurable: bool = False,
    publishable: bool = False,
    status: str = 'active',
    updated_at: str = '',
    priority: Optional[int] = None,
    version: str = '',
    effective_from: str = '',
    severity: str = '',
    enabled: Optional[bool] = None,
    # [规则模型 M7-2 2026-11-12] 治理字段（M1 处置动作 / FR-006 命中策略与排序口径 / 时效档）
    disposition: str = '',
    hit_policy: str = '',
    order_by: Optional[List[str]] = None,
    effective_to: str = '',
    # [§4.7 2026-11-21] R5 试运行开关：来源未声明时留空，不臆造默认值。
    dry_run: Optional[bool] = None,
    source_tags: Optional[Iterable[str]] = None,
    detail: Optional[Dict[str, Any]] = None,
    layer: str = 'L2',
    links: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, Any]:
    item = {
        'rule_key': rule_key,
        'layer': layer,
        'name': name or rule_key,
        'rule_type': rule_type or '',
        'source': source,
        'source_tags': list(source_tags or []),
        'scope_bo': scope_bo or '',
        'factors': factors or {},
        'configurable': bool(configurable),
        'publishable': bool(publishable),
        'status': status or 'active',
        'updated_at': updated_at or '',
        'priority': priority,
        # FR-007：治理字段（时效档）——validation 页签需要 version / effective_from
        'version': version or '',
        'effective_from': effective_from or '',
        # FR-007：validation 页签需要 severity / enabled（来源未提供时如实留空）
        'severity': severity or '',
        'enabled': enabled,
        # [规则模型 M7-2 2026-11-12] 治理字段如实透出；来源未声明时留空，不臆造默认值。
        'disposition': disposition or '',
        'hit_policy': hit_policy or '',
        'order_by': list(order_by or []),
        'effective_to': effective_to or '',
        'dry_run': dry_run,
        'detail': detail or {},
    }
    if links:
        item['links'] = links
    return item


# ----------------------------------------------------------------------
# 各来源适配器
# ----------------------------------------------------------------------

def _bo_yaml_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    from meta.core.models import registry
    from meta.core.rule_provider import get_rule_provider

    provider = get_rule_provider()
    items: List[Dict[str, Any]] = []
    for bo_id, meta_obj in (registry.get_all() or {}).items():
        for index, rule in enumerate(provider.get_rules(meta_obj)):
            rule_id = str(getattr(rule, 'id', '') or f'rule_{index}')
            rule_type = str(_enum(getattr(rule, 'rule_type', '')))
            # [R6a 2026-11-20] 目录分组取自规则类型注册表（新类型只加元数据）。
            type_spec = get_rule_type_spec(rule_type)
            tags = [type_spec.catalog_group] if type_spec and type_spec.catalog_group else []
            # [notification M8-4 2026-11-16] 逻辑来源标签：规则仍由 bo_yaml 承载，
            # 通过 source_tags 让通知页签 / 来源筛选可见（spec §13.3）。
            if 'notification' in (getattr(rule, 'source_tags', None) or []):
                tags.append('notification')
            custom = getattr(rule, 'custom', None) or {}
            detail = {
                'condition': str(getattr(rule, 'condition', '') or ''),
                'action': str(getattr(rule, 'action', '') or ''),
                'message': str(getattr(rule, 'message', '') or ''),
                'error_code': str(getattr(rule, 'error_code', '') or ''),
                'target_fields': list(getattr(rule, 'target_fields', []) or []),
                'triggers': [str(_enum(t)) for t in (getattr(rule, 'triggers', []) or [])],
                'declared_at': f'meta/schemas/{bo_id}.yaml#rules[{index}]',
            }
            # [规则中心 UI 下沉 2026-11-17] 通知规则路由字段如实透出（不臆造默认）。
            if 'notification' in tags:
                recipients = list(getattr(rule, 'recipients', None) or [])
                detail.update({
                    'event_name': str(getattr(rule, 'event_name', '') or ''),
                    'condition_summary': str(getattr(rule, 'condition', '') or ''),
                    'channels': list(getattr(rule, 'channels', None) or []),
                    'recipients': recipients,
                    'recipient_kinds': sorted({
                        str(item.get('kind') or '')
                        for item in recipients if isinstance(item, dict)
                        and item.get('kind')
                    }),
                    'dedupe': str(getattr(rule, 'dedupe', '') or ''),
                })
            items.append(_descriptor(
                'bo_yaml',
                bo_yaml_key(bo_id, rule_id),
                str(getattr(rule, 'name', '') or rule_id),
                rule_type=rule_type,
                scope_bo=bo_id,
                configurable=False,
                status='active' if getattr(rule, 'enabled', True) else 'inactive',
                priority=getattr(rule, 'priority', None),
                # FR-007：规则未声明版本/生效期时留空，不臆造默认值
                version=str(getattr(rule, 'version', '')
                            or custom.get('version', '') or ''),
                effective_from=str(getattr(rule, 'effective_from', '')
                                   or custom.get('effective_from', '') or ''),
                # FR-007：validation 页签列 severity / enabled
                severity=str(_enum(getattr(rule, 'severity', '')) or ''),
                enabled=bool(getattr(rule, 'enabled', True)),
                # [规则模型 M7-2 2026-11-12] 治理字段如实传值（未声明留空，不臆造默认）
                disposition=str(_enum(getattr(rule, 'action', '')) or ''),
                hit_policy=str(getattr(rule, 'hit_policy', '') or ''),
                order_by=list(getattr(rule, 'order_by', []) or []),
                effective_to=str(getattr(rule, 'effective_to', '') or ''),
                dry_run=(
                    getattr(rule, 'dry_run', None)
                    if getattr(rule, 'dry_run', None) is not None
                    else custom.get('dry_run')
                ),
                source_tags=tags,
                layer='L1',
                detail=detail,
            ))
        # 状态目录（S1 states）：与 validation 同范式挂 bo_yaml 载体，用 source_tags 区分页签
        for state in (getattr(meta_obj, 'states', []) or []):
            code = str(getattr(state, 'code', '') or '')
            if not code:
                continue
            items.append(_descriptor(
                'bo_yaml',
                bo_yaml_key(bo_id, f'state.{code}'),
                str(getattr(state, 'label', '') or code),
                rule_type='state_machine',
                scope_bo=bo_id,
                configurable=False,
                status='active',
                source_tags=['state_machine'],
                layer='L1',
                detail={
                    'code': code,
                    'category': str(getattr(state, 'category', '') or ''),
                    'is_system_locked': bool(getattr(state, 'is_system_locked', False)),
                    'seq': int(getattr(state, 'seq', 0) or 0),
                    'declared_at': f'meta/schemas/{bo_id}.yaml#states',
                },
            ))
    return items


def _control_parameter_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    from meta.services.control_parameter_service import get_control_parameter_resolver

    resolver = get_control_parameter_resolver()
    def_clause, def_params = _shared_scope_clause(resolver.ds, 'control_parameter_defs')
    defs = _scoped_query_with_params(
        resolver.ds,
        "SELECT * FROM control_parameter_defs"
        + (' WHERE ' + def_clause if def_clause else '') + ' ORDER BY code',
        def_params)
    val_clause, val_params = _shared_scope_clause(resolver.ds, 'control_parameter_values')
    values = _scoped_query_with_params(
        resolver.ds,
        'SELECT * FROM control_parameter_values'
        + (' WHERE ' + val_clause if val_clause else ''),
        val_params)
    grouped: Dict[Any, List[Dict[str, Any]]] = {}
    for row in values:
        grouped.setdefault(row.get('control_parameter_id'), []).append(row)

    items: List[Dict[str, Any]] = []
    for definition in defs:
        code = str(definition.get('code') or '')
        status = str(definition.get('status') or 'active')
        # 默认只看生效态，与运行时读取口径一致；发布流 / 试算显式开启（spec §9.6.2）
        if not include_draft and status != 'active':
            continue
        rows = grouped.get(definition.get('id'), [])
        factors = {
            'domain': definition.get('domain') or '',
            'value_type': definition.get('value_type') or '',
            'default_value': definition.get('default_value'),
            'value_count': len(rows),
        }
        # 容差语义列（M6a-1）：只有配置了方向/基准的参数才透出，避免污染其它域
        for name in ('tolerance_direction', 'tolerance_basis'):
            if definition.get(name):
                factors[name] = definition.get(name)
        items.append(_descriptor(
            'control_parameter',
            control_parameter_key(code),
            str(definition.get('name') or code),
            rule_type='control_parameter',
            factors=factors,
            configurable=True,
            publishable=True,
            status=status,
            links=links_for('control_parameter', status),
            detail={
                'condition': str(definition.get('description') or ''),
                'values': rows[:20],
                'values_truncated': len(rows) > 20,
            },
        ))
    return items


def _line_type_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    from meta.services.line_type_service import get_line_type_resolver

    resolver = get_line_type_resolver()
    rows = _query(
        resolver.ds,
        "SELECT * FROM line_type_assignments "
        "ORDER BY document_type_id, specificity_rank DESC, id",
        table='line_type_assignments',
    )
    items: List[Dict[str, Any]] = []
    for row in rows:
        status = str(row.get('status') or 'active')
        if not include_draft and status != 'active':
            continue
        doc_type_id = row.get('document_type_id')
        item_group_id = row.get('item_group_id')
        key = line_type_key(doc_type_id, item_group_id)
        items.append(_descriptor(
            'line_type',
            key,
            f'单据类型 {doc_type_id} / 物料组 {item_group_id if item_group_id is not None else "默认"}',
            rule_type='line_type_assignment',
            factors={
                'document_type_id': doc_type_id,
                'item_group_id': item_group_id,
                'line_type_id': row.get('line_type_id'),
                'specificity_rank': row.get('specificity_rank'),
            },
            configurable=True,
            publishable=True,
            status=status,
            links=links_for('line_type', status),
            detail={'condition': str(row.get('description') or '')},
        ))
    return items


def _doc_flow_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    from meta.core.doc_flow_header_contract import build_header_contract
    from meta.core.doc_flow_node_groups import build_node_groups, node_group_detail
    from meta.core.rule_provider import list_doc_flow_rules

    rules = list_doc_flow_rules(_meta_db())
    # FR-013：节点组是 YAML 元数据 + doc_flow_rule 的只读投影，不落库。
    groups = build_node_groups(rules)

    items: List[Dict[str, Any]] = []
    for rule in rules:
        rule_id = str(rule.get('rule_id') or '')
        detail = {
            'field_map': rule.get('field_map') or {},
            'split_key': rule.get('split_key') or [],
            'pool': rule.get('pool'),
            'source_qty_field': rule.get('source_qty_field'),
            'target_line_bo': rule.get('target_line_bo') or '',
            'head_fk_field': rule.get('head_fk_field') or '',
            'display_fields': rule.get('display_fields') or [],
        }
        node_group = node_group_detail(
            groups, str(rule.get('source_bo') or ''))
        if node_group:
            detail['node_group'] = node_group
        # TBD-007 P0：计划行角色与头字段契约均为只读增量字段（零 DDL）。
        detail['source_role'] = (node_group or {}).get('node_role', '')
        detail['header_contract'] = build_header_contract(rule)

        items.append(_descriptor(
            'doc_flow',
            doc_flow_key(rule_id),
            f"{rule.get('source_bo')} → {rule.get('target_bo')}",
            rule_type='doc_flow',
            factors={
                'source_bo': rule.get('source_bo'),
                'target_bo': rule.get('target_bo'),
                'pool': rule.get('pool'),
            },
            # L1 声明：单据流结构由 YAML/代码定义，规则中心只读
            configurable=False,
            status=str(rule.get('status') or 'active'),
            updated_at=str(rule.get('updated_at') or ''),
            detail=detail,
        ))
    return items


def _approval_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    from meta.core.models import registry

    items: List[Dict[str, Any]] = []
    for bo_id, meta_obj in (registry.get_all() or {}).items():
        approval = getattr(meta_obj, 'approval', None)
        if not approval:
            continue
        items.append(_descriptor(
            'approval',
            approval_key(bo_id),
            f'{getattr(meta_obj, "name", bo_id)} 审批策略',
            rule_type='approval',
            scope_bo=bo_id,
            configurable=False,
            layer='L1',
            detail={'declaration': approval},
        ))
    return items


def _scope_summary(assignments: List[Dict[str, Any]]) -> str:
    """作用域摘要：按分配行拼一段可读文本（目录列展示用，不参与求值）。"""
    if not assignments:
        return '未声明作用域'
    parts: List[str] = []
    for row in assignments[:3]:
        segment = str(row.get('scope_type') or '')
        ref_id = row.get('scope_ref_id')
        if ref_id is not None:
            segment = f'{segment}:{ref_id}'
        dest_org_id = row.get('dest_org_id')
        if dest_org_id is not None:
            segment = f'{segment}@{dest_org_id}'
        dest_location_id = row.get('dest_location_id')
        if dest_location_id is not None:
            segment = f'{segment}/库位{dest_location_id}'
        parts.append(segment)
    if len(assignments) > 3:
        parts.append(f'等{len(assignments)}项')
    return '；'.join(parts)


def _sourcing_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    """供应来源规则目录（只读）：BO 生命周期，不进入统一发布流。"""
    data_source = _meta_db()
    rules = _query(
        data_source, "SELECT * FROM sourcing_rules ORDER BY code",
        table='sourcing_rules')
    try:
        assignments = _query(
            data_source,
            "SELECT * FROM sourcing_rule_assignments "
            "ORDER BY rule_id, specificity_rank DESC, seq, id",
            table='sourcing_rule_assignments',
        )
    except RuleCatalogError as exc:  # 子表缺失不阻断规则头可见性
        logger.warning('[rule_catalog] sourcing 作用域读取失败: %s', exc)
        assignments = []

    grouped: Dict[Any, List[Dict[str, Any]]] = {}
    for row in assignments:
        grouped.setdefault(row.get('rule_id'), []).append(row)

    items: List[Dict[str, Any]] = []
    for rule in rules:
        code = str(rule.get('code') or '')
        status = str(rule.get('status') or 'draft')
        # 默认只看生效态，与运行时读取口径一致；草稿由详情/发布流显式开启
        if not include_draft and status != 'active':
            continue
        scopes = grouped.get(rule.get('id'), [])
        items.append(_descriptor(
            'sourcing',
            sourcing_key(code),
            str(rule.get('name') or code),
            rule_type='sourcing',
            factors={
                'rule_usage': rule.get('rule_usage') or '',
                'effectivity_start': rule.get('effectivity_start'),
                'effectivity_end': rule.get('effectivity_end'),
                'scope_count': len(scopes),
                'scope_summary': _scope_summary(scopes),
            },
            configurable=False,
            publishable=False,
            status=status,
            updated_at=str(rule.get('updated_at') or ''),
            links={'edit': {'target': 'sourcing_rule'}},
            detail={
                'condition': str(rule.get('description') or ''),
                'scope': scopes[:20],
                'scope_truncated': len(scopes) > 20,
            },
        ))
    return items


def _integration_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    """集成出站路由目录（只读）：载体 ``meta/integrations/integration_routes.yaml``。"""
    from meta.core.integration_route_registry import get_integration_routes

    items: List[Dict[str, Any]] = []
    for rule in get_integration_routes().rules:
        trigger = dict(rule.get('trigger') or {})
        target = dict(rule.get('target') or {})
        rule_key = str(rule.get('rule_key') or '')
        items.append(_descriptor(
            'integration',
            rule_key,
            '%s → %s' % (rule.get('object_type') or '',
                         target.get('connection') or ''),
            rule_type='trigger',
            scope_bo=str(rule.get('object_type') or ''),
            factors={
                'event_name': trigger.get('event_name') or '',
                'connection': target.get('connection') or '',
                'endpoint': target.get('endpoint') or '',
            },
            configurable=False,
            status='active' if rule.get('enabled', True) else 'inactive',
            priority=rule.get('priority'),
            effective_from=str(rule.get('effective_from') or ''),
            effective_to=str(rule.get('effective_to') or ''),
            hit_policy='all',
            order_by=['priority', 'rule_key'],
            enabled=bool(rule.get('enabled', True)),
            detail={
                'trigger': trigger,
                'target': target,
                'payload': dict(rule.get('payload') or {}),
                'failure_policy': dict(rule.get('failure_policy') or {}),
            },
            layer='L1',
        ))
    return items


def _numbering_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    """编号序列只读目录：``number_sequences`` + 单据类型的默认序列引用。

    只回答「有哪些号段、被哪些单据类型使用」，不参与运行时取号
    （取号见 ``document_number_service``），也不进入 trace 求值。
    """
    data_source = _meta_db()
    sequences = _query(
        data_source,
        'SELECT id, code, name, pattern, date_field, start_value, on_exhaust, status '
        'FROM number_sequences ORDER BY code',
        table='number_sequences')
    try:
        links = _query(
            data_source,
            'SELECT scope_bo, code, name, number_sequence_id FROM type_definitions '
            'WHERE number_sequence_id IS NOT NULL')
    except RuleCatalogError as exc:  # 类型引用缺失不阻断号段本身可见
        logger.warning('[rule_catalog] numbering 类型引用读取失败: %s', exc)
        links = []

    by_sequence: Dict[str, List[Dict[str, Any]]] = {}
    for row in links:
        by_sequence.setdefault(str(row.get('number_sequence_id')), []).append(row)

    items: List[Dict[str, Any]] = []
    for sequence in sequences:
        code = str(sequence.get('code') or '')
        status = str(sequence.get('status') or 'active')
        if not include_draft and status != 'active':
            continue
        doc_types = by_sequence.get(str(sequence.get('id')), [])
        items.append(_descriptor(
            'numbering',
            numbering_key(code),
            str(sequence.get('name') or code),
            rule_type='numbering',
            scope_bo=str((doc_types[0].get('scope_bo') if doc_types else '') or ''),
            configurable=False,
            status=status,
            factors={
                'document_types': ','.join(
                    str(item.get('code') or '') for item in doc_types),
                'usage_count': len(doc_types),
            },
            source_tags=['numbering'],
            detail={
                'pattern': str(sequence.get('pattern') or ''),
                'scope_fields': str(sequence.get('scope_fields') or ''),
                'date_field': str(sequence.get('date_field') or ''),
                'start_value': sequence.get('start_value'),
                'on_exhaust': str(sequence.get('on_exhaust') or ''),
                'document_types': [
                    {'code': str(item.get('code') or ''),
                     'name': str(item.get('name') or ''),
                     'scope_bo': str(item.get('scope_bo') or '')}
                    for item in doc_types
                ],
                'declared_at': 'number_sequences',
            },
        ))
    return items


def _reverse_contract_descriptors(*, include_draft: bool = False) -> List[Dict[str, Any]]:
    """[§4.7 2026-11-21] 逆向契约只读索引。

    契约真源 = meta/seeds/reverse_policy.yaml；执行方是服务层
    （receipt / shipment），规则引擎不求值，因此本来源只提供
    detail / view_source，不提供编辑、发布与试算。
    """
    from meta.services.reverse_policy_service import load_reverse_policies

    items: List[Dict[str, Any]] = []
    for contract in load_reverse_policies():
        contract_id = str(contract.get('id') or '')
        if not contract_id:
            continue
        limit = contract.get('limit') or {}
        doc_type = str(contract.get('doc_type') or contract.get('source_doc_type') or '')
        items.append(_descriptor(
            'reverse_contract',
            f'reverse:{contract_id}',
            f"逆向契约 {contract_id}",
            rule_type='reverse_contract',
            scope_bo=str(contract.get('bo') or ''),
            factors={'document_type': doc_type},
            configurable=False,
            publishable=False,
            status='active' if contract.get('enabled') else 'inactive',
            enabled=bool(contract.get('enabled')),
            source_tags=['reverse_contract'],
            detail={
                'mode': str(contract.get('mode') or ''),
                'role': str(contract.get('role') or ''),
                'line_bo': str(contract.get('line_bo') or ''),
                'document_type': doc_type,
                'direction': str(contract.get('direction') or ''),
                'limit_source': str(limit.get('source') or ''),
                'basis': str(limit.get('basis') or ''),
                'group_by': str(limit.get('group_by') or ''),
                'posting': str(contract.get('posting') or ''),
                'numbering': str(contract.get('numbering') or ''),
                'executor': 'service:reverse_policy_service',
                'declared_at': 'meta/seeds/reverse_policy.yaml',
            },
            layer='L1',
            links={'source': {'file': 'meta/seeds/reverse_policy.yaml'}},
        ))
    return items


def _contract_clause_descriptors(
        *, include_draft: bool = False) -> List[Dict[str, Any]]:
    """合同条款触发规则只读目录（真源 contract_clause_rules 表）。

    展示「当前租户生效的条款触发规则」：平台租户（0）与租户级按 ``rule_key``
    合并后的结果。``source_layer`` 标识来自平台继承还是租户覆盖；写入/发布走
    ``contract_clause_rule`` 发布目标，运行期求值见 trace 场景 ``contract_clause``。
    """
    from meta.core.tenant_context import current_tenant_id
    from meta.services.contract_clause_rule_service import load_all_rules

    tenant_id = current_tenant_id()
    try:
        rules = load_all_rules(tenant_id, ds=_meta_db())
    except Exception as exc:  # noqa: BLE001 - 单来源失败不影响其它来源
        logger.warning('[rule_catalog] contract_clause 读取失败: %s', exc)
        raise RuleCatalogError(str(exc)) from exc

    items: List[Dict[str, Any]] = []
    for rule in rules:
        rule_key = str(getattr(rule, 'rule_key', '') or '')
        if not rule_key:
            continue
        effective_from = getattr(rule, 'effective_from', None)
        effective_to = getattr(rule, 'effective_to', None)
        factors: Dict[str, Any] = {
            'source_layer': getattr(rule, 'source_layer', ''),
            'overridden': bool(getattr(rule, 'overridden', False)),
        }
        if getattr(rule, 'contract_type_id', None) is not None:
            factors['contract_type_id'] = rule.contract_type_id
        items.append(_descriptor(
            'contract_clause',
            'contract_clause:%s' % rule_key,
            '条款触发 %s' % rule_key,
            rule_type='constraint',
            scope_bo='contract',
            factors=factors,
            configurable=True,
            publishable=True,
            status='active',
            priority=getattr(rule, 'priority', None),
            version=str(getattr(rule, 'version', '') or ''),
            effective_from=(effective_from.isoformat()
                            if effective_from else ''),
            effective_to=effective_to.isoformat() if effective_to else '',
            enabled=bool(getattr(rule, 'enabled', True)),
            hit_policy='all',
            order_by=['priority', 'rule_key'],
            source_tags=['contract_clause', 'tenant'],
            detail={
                'tenant_id': getattr(rule, 'tenant_id', None),
                'source_layer': getattr(rule, 'source_layer', ''),
                'overridden': bool(getattr(rule, 'overridden', False)),
                'contract_type_id': getattr(rule, 'contract_type_id', None),
                'when': getattr(rule, 'when', {}) or {},
                'required_clause_codes': list(
                    getattr(rule, 'required_clause_codes', []) or []),
                'declared_at': 'contract_clause_rules',
            },
            layer='L1',
            links=links_for('contract_clause', 'active'),
        ))
    return items


def _decision_table_descriptors(
        *, include_draft: bool = False) -> List[Dict[str, Any]]:
    """决策表只读目录（真源 decision_tables + decision_table_entries）。"""
    from meta.core.decision_table_compiler import ROW_ORDER, parse_json_field
    from meta.core.rule_keys import decision_table_key
    from meta.services.decision_table_service import DecisionTableService

    service = DecisionTableService(_meta_db())
    rows = service.list_tables(include_inactive=False)
    # 同 code 只输出一条：默认 active；include_draft 时优先 draft
    chosen: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = str(row.get('code') or '')
        if not code:
            continue
        status = str(row.get('status') or '')
        current = chosen.get(code)
        if current is None:
            chosen[code] = row
            continue
        if include_draft and status == 'draft' and current.get('status') != 'draft':
            chosen[code] = row
        elif not include_draft and status == 'active':
            chosen[code] = row
    items: List[Dict[str, Any]] = []
    for code, row in chosen.items():
        status = str(row.get('status') or 'active')
        if not include_draft and status != 'active':
            continue
        entry_count = row.get('entry_count')
        if entry_count is None:
            entry_count = len(service._entries_for(row.get('id')))
        entries_detail = []
        try:
            for entry in service._entries_for(row.get('id')):
                condition = parse_json_field(entry.get('condition_json'))
                output = parse_json_field(entry.get('output_json'))
                entries_detail.append({
                    'id': entry.get('id'),
                    'seq': entry.get('seq'),
                    'condition': condition,
                    'condition_json': entry.get('condition_json'),
                    'output_json': entry.get('output_json'),
                    'output': output,
                    'is_enabled': bool(entry.get('enabled', True)),
                    'effective_from': str(entry.get('effective_from') or ''),
                    'effective_to': str(entry.get('effective_to') or ''),
                })
        except Exception as exc:  # noqa: BLE001
            logger.warning('[rule_catalog] 决策表明細读取失败 %s: %s', code, exc)
        items.append(_descriptor(
            'decision_table',
            decision_table_key(code),
            str(row.get('name') or code),
            rule_type='decision_table',
            scope_bo=str(row.get('object_id') or ''),
            factors={
                'decision_type': str(row.get('decision_type') or ''),
                'hit_policy': str(row.get('hit_policy') or ''),
                'entry_count': int(entry_count or 0),
            },
            configurable=True,
            publishable=True,
            status=status,
            version=str(row.get('version') or ''),
            effective_from=str(row.get('effective_from') or ''),
            effective_to=str(row.get('effective_to') or ''),
            hit_policy=str(row.get('hit_policy') or ''),
            order_by=[item.split(' ')[0] for item in ROW_ORDER],
            enabled=True,
            source_tags=['decision_table', 'tenant'],
            detail={
                'decision_type': str(row.get('decision_type') or ''),
                'object_id': str(row.get('object_id') or ''),
                'hit_policy': str(row.get('hit_policy') or ''),
                'entry_count': int(entry_count or 0),
                'entries': entries_detail,
                'row_order': list(ROW_ORDER),
                'declared_at': 'decision_tables',
                'tenant_id': row.get('tenant_id'),
            },
            layer='L1',
            links=links_for('decision_table', status),
        ))
    return items


def _decision_definition_descriptors(
        *, include_draft: bool = False) -> List[Dict[str, Any]]:
    """命名决策定义目录（真源 decision_definitions + decision_dependencies）。"""
    from meta.core.rule_keys import decision_definition_key
    from meta.core.tenant_sql_guard import tenant_scoped_query

    data_source = _meta_db()
    rows = tenant_scoped_query(
        data_source,
        'SELECT * FROM decision_definitions ORDER BY key ASC, id DESC',
        ()) or []
    chosen: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = str(row.get('key') or '')
        if not key:
            continue
        status = str(row.get('status') or '')
        current = chosen.get(key)
        if current is None:
            chosen[key] = row
        elif include_draft and status == 'draft':
            chosen[key] = row
        elif not include_draft and status == 'active':
            chosen[key] = row
        elif current.get('status') == 'inactive' and status in ('draft', 'active'):
            chosen[key] = row
    items: List[Dict[str, Any]] = []
    for key, row in chosen.items():
        status = str(row.get('status') or 'active')
        if not include_draft and status != 'active':
            continue
        deps = tenant_scoped_query(
            data_source,
            'SELECT depends_on_key, seq FROM decision_dependencies '
            'WHERE decision_id = ? ORDER BY seq ASC, id ASC',
            (row.get('id'),)) or []
        dependencies = [
            {'depends_on_key': str(dep.get('depends_on_key') or ''),
             'seq': dep.get('seq')}
            for dep in deps
        ]
        items.append(_descriptor(
            'decision_definition',
            decision_definition_key(key),
            str(row.get('name') or key),
            rule_type='decision_definition',
            scope_bo=str(row.get('source_object_id') or ''),
            factors={
                'source_kind': str(row.get('source_kind') or ''),
                'source_table_code': str(row.get('source_table_code') or ''),
                'source_object_id': str(row.get('source_object_id') or ''),
                'dependency_count': len(dependencies),
            },
            configurable=True,
            publishable=True,
            status=status,
            version=str(row.get('version') or ''),
            effective_from=str(row.get('effective_from') or ''),
            effective_to=str(row.get('effective_to') or ''),
            enabled=True,
            source_tags=['decision_definition', 'tenant'],
            detail={
                'key': key,
                'source_kind': str(row.get('source_kind') or ''),
                'source_table_code': str(row.get('source_table_code') or ''),
                'source_object_id': str(row.get('source_object_id') or ''),
                'source_rule_type': str(row.get('source_rule_type') or ''),
                'source_rule_key_prefix': str(
                    row.get('source_rule_key_prefix') or ''),
                'dependencies': dependencies,
                'declared_at': 'decision_definitions',
                'tenant_id': row.get('tenant_id'),
            },
            layer='L1',
            links=links_for('decision_definition', status),
        ))
    return items


def _decision_variant_descriptors(
        *, include_draft: bool = False) -> List[Dict[str, Any]]:
    """决策变体目录（真源 decision_variants；spec-rule-model §15.1.4）。"""
    from meta.core.rule_keys import decision_variant_key
    from meta.core.tenant_sql_guard import tenant_scoped_query

    data_source = _meta_db()
    try:
        rows = tenant_scoped_query(
            data_source,
            'SELECT * FROM decision_variants ORDER BY code ASC, id DESC',
            ()) or []
    except Exception as exc:  # noqa: BLE001
        raise RuleCatalogError(str(exc)) from exc
    chosen: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = str(row.get('code') or '')
        if not code:
            continue
        status = str(row.get('status') or '')
        current = chosen.get(code)
        if current is None:
            chosen[code] = row
        elif include_draft and status == 'draft':
            chosen[code] = row
        elif not include_draft and status == 'active':
            chosen[code] = row
        elif (current.get('status') == 'inactive'
              and status in ('draft', 'active')):
            chosen[code] = row
    items: List[Dict[str, Any]] = []
    for code in sorted(chosen):
        row = chosen[code]
        status = str(row.get('status') or 'active')
        if not include_draft and status != 'active':
            continue
        try:
            priority = int(row.get('priority') or 0)
        except (TypeError, ValueError):
            priority = 0
        detail = {
            'code': code,
            'target_type': str(row.get('target_type') or ''),
            'base_key': str(row.get('base_key') or ''),
            'variant_key': str(row.get('variant_key') or ''),
            'scope_org_id': row.get('scope_org_id') or '',
            'scope_document_type': row.get('scope_document_type') or '',
            'scope_role_code': row.get('scope_role_code') or '',
            'priority': priority,
            'effective_from': str(row.get('effective_from') or ''),
            'effective_to': str(row.get('effective_to') or ''),
            'status': status,
            'version': str(row.get('version') or ''),
            'previous_ids': row.get('previous_ids'),
            'declared_at': 'decision_variants',
            'tenant_id': row.get('tenant_id'),
        }
        items.append(_descriptor(
            'decision_variant',
            decision_variant_key(code),
            str(row.get('name') or code),
            rule_type='decision_variant',
            scope_bo=str(row.get('base_key') or ''),
            factors={
                'target_type': detail['target_type'],
                'base_key': detail['base_key'],
                'variant_key': detail['variant_key'],
                'scope_org_id': detail['scope_org_id'],
                'scope_document_type': detail['scope_document_type'],
                'scope_role_code': detail['scope_role_code'],
                'priority': priority,
            },
            configurable=True,
            publishable=True,
            status=status,
            version=detail['version'],
            priority=priority,
            effective_from=detail['effective_from'],
            effective_to=detail['effective_to'],
            enabled=True,
            source_tags=['decision_variant', 'tenant'],
            detail=detail,
            layer='L1',
            links=links_for('decision_variant', status),
        ))
    return items


_ADAPTERS = {
    'bo_yaml': _bo_yaml_descriptors,
    'control_parameter': _control_parameter_descriptors,
    'line_type': _line_type_descriptors,
    'doc_flow': _doc_flow_descriptors,
    'approval': _approval_descriptors,
    'sourcing': _sourcing_descriptors,
    'integration': _integration_descriptors,
    'numbering': _numbering_descriptors,
    'reverse_contract': _reverse_contract_descriptors,
    'contract_clause': _contract_clause_descriptors,
    'decision_table': _decision_table_descriptors,
    'decision_definition': _decision_definition_descriptors,
    'decision_variant': _decision_variant_descriptors,
}


# ----------------------------------------------------------------------
# 对外入口
# ----------------------------------------------------------------------

class RuleCatalogService:
    """规则目录聚合服务（只读）。"""

    #: 属性变量清单的上一版静态快照（派生失败时回退，IF-004）
    _attribute_variables_snapshot: Optional[Dict[str, Any]] = None

    def __init__(self, view_path: str = VIEW_CONFIG_PATH):
        self._view_path = view_path
        self._view_config: Optional[Dict[str, Any]] = None

    # -- 视图元数据 ----------------------------------------------------

    def get_view_config(self, data_source: Any = None) -> Dict[str, Any]:
        if self._view_config is not None:
            return self._view_config
        try:
            with open(self._view_path, 'r', encoding='utf-8') as handle:
                raw = handle.read()
            config = yaml.safe_load(raw) or {}
        except FileNotFoundError:
            raise RuleCatalogError(f'规则中心视图元数据不存在: {self._view_path}')
        except Exception as exc:  # noqa: BLE001
            raise RuleCatalogError(f'规则中心视图元数据解析失败: {exc}') from exc

        self._validate_view_config(config)
        # 声明源是场景注册表：校验通过后按注册表重排/派生，响应不再依赖 YAML 顺序
        declared_sources = {
            str(entry['id'] if isinstance(entry, dict) else entry): entry
            for entry in (config.get('sources') or [])
        }
        config['sources'] = [
            declared_sources.get(source_id, {'id': source_id, 'label': source_id})
            for source_id in SOURCES
        ]
        trace = config.setdefault('trace', {})
        trace['scenarios'] = list(TRACE_SCENARIOS)
        # IF-004：按场景下发因子轴（含 sourcing 四轴），旧 factor_keys 保持兼容
        trace['scenario_factor_keys'] = {
            scenario: list(keys)
            for scenario, keys in SCENARIO_FACTOR_KEYS.items()
        }
        config['filter_options'] = self._derive_filter_options(config)
        # [规则中心 UI 下沉 2026-11-17] 通知规则枚举由后端单真源下发，前端不再写死。
        config['notification_options'] = {
            'events': list(EVENT_OPTIONS),
            'channels': list(DELIVERY_CHANNELS),
            'recipient_kinds': [
                {'id': kind, 'label': RECIPIENT_KIND_LABELS.get(kind, kind)}
                for kind in sorted(RECIPIENT_KINDS)
            ],
            'dedupe_modes': [
                {'id': mode, 'label': DEDUPE_MODE_LABELS.get(mode, mode)}
                for mode in sorted(DEDUPE_MODES)
            ],
        }
        # [spec-rule-model M4/M5 2026-12-18] 决策表 / 命名决策编辑器的值域由代码注册表派生。
        from meta.core.decision_runtime import VALID_SOURCE_KINDS
        from meta.core.decision_table_compiler import (
            MVP_DECISION_TYPES,
            ROW_ORDER,
            VALIDATION_DISPOSITIONS,
        )
        from meta.core.rule_decisions import DECISION_TABLE_OUTPUT_SEVERITIES
        from meta.core.rule_hit_policy import HIT_POLICIES

        from meta.core import rule_customization as rc
        from meta.core.schema_metadata import schema_field_labels, schema_field_meta

        variant_labels = schema_field_labels('decision_variant')
        parameter_dims = []
        for sort_index, spec in enumerate(rc.PARAMETER_DIM_SPECS):
            meta = schema_field_meta('control_parameter_value', spec.dim) or {}
            parameter_dims.append({
                'dim': spec.dim,
                'context_attr': spec.context_attr,
                'label': meta.get('label') or spec.dim,
                'data_type': meta.get('type') or 'string',
                'nullable': bool(meta.get('nullable', True)),
                'max_length': meta.get('max_length'),
                'sort': sort_index,
            })
        config['decision_meta'] = {
            'decision_types': list(MVP_DECISION_TYPES),
            'output_severities': list(DECISION_TABLE_OUTPUT_SEVERITIES),
            'hit_policies': list(HIT_POLICIES),
            'validation_dispositions': list(VALIDATION_DISPOSITIONS),
            'row_order': list(ROW_ORDER),
            'source_kinds': list(VALID_SOURCE_KINDS),
            'rule_types': list(RULE_TYPES),
            # [spec-rule-model M9a-3] 定制上下文元数据由 rule_customization owner 派生
            'customization': {
                'axes': [
                    {
                        'axis': spec.axis,
                        'id': spec.axis,
                        'scope_column': spec.scope_column,
                        'context_fact': spec.context_fact,
                        'data_type': spec.data_type,
                        'specificity_rank': spec.specificity_rank,
                        'label_key': spec.label_key,
                        'label': variant_labels.get(
                            spec.scope_column, spec.axis),
                    }
                    for spec in rc.AXIS_SPECS
                ],
                'specificity_order': list(rc.SPECIFICITY_ORDER),
                'target_types': list(rc.VARIANT_TARGET_TYPES),
                'context_facts': [
                    spec['field_id'] for spec in rc.context_fact_specs()],
                'effective_at_fact': 'context.effective_at',
                'fields': variant_labels,
                'parameter_dims': parameter_dims,
            },
        }
        # [规则中心 UI 下沉 2026-11-17] P2 标记由动作清单派生，前端不再硬编码动作名。
        for tab in (config.get('tabs') or []):
            tab['p2'] = bool(set(tab.get('actions') or []) & set(P2_ACTIONS))
        variables = self._derive_attribute_variables(data_source)
        if variables is not None:
            RuleCatalogService._attribute_variables_snapshot = variables
            config['attribute_variables'] = variables
        elif RuleCatalogService._attribute_variables_snapshot is not None:
            config['attribute_variables'] = (
                RuleCatalogService._attribute_variables_snapshot)
        else:
            config['attribute_variables'] = {}
        # 响应自带版本与内容指纹，消费端可据此感知元数据变更（spec §13 F-13-10）
        config['hash'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()
        self._view_config = config
        return config

    @staticmethod
    def _derive_attribute_variables(
            data_source: Any = None) -> Optional[Dict[str, Any]]:
        """按对象派生可配置属性变量；失败返回 None（保留上一版快照）。"""
        if data_source is None:
            try:
                data_source = _meta_db()
            except Exception as exc:  # noqa: BLE001
                logger.warning('view-config 属性变量派生失败（无数据源）: %s', exc)
                return None
        try:
            rows = data_source.query(
                "SELECT DISTINCT scope_ref FROM attribute_scopes "
                "WHERE scope_type = 'object' AND status = 'active'") or []
            from meta.core.attribute_provider import AttributeProvider
            from meta.core.tenant_context import current_tenant_id
            provider = AttributeProvider(
                data_source, tenant_id=current_tenant_id())
            result: Dict[str, Any] = {}
            for row in rows:
                bo_id = str(row.get('scope_ref') or '')
                if not bo_id:
                    continue
                result[bo_id] = provider.available_variables(bo_id)
            return result
        except Exception as exc:  # noqa: BLE001
            logger.warning('view-config 属性变量派生失败，保留上一版快照: %s', exc)
            return None

    @staticmethod
    def _derive_filter_options(config: Dict[str, Any]) -> Dict[str, Any]:
        """动态筛选项由代码声明派生，YAML 只保留静态封闭值域（spec §13.4）。"""
        options = dict(config.get('filter_options') or {})
        options['source'] = list(SOURCES)
        options['rule_type'] = list(RULE_TYPES)
        return options

    @staticmethod
    def _validate_view_config(config: Dict[str, Any]) -> None:
        from meta.core.rule_keys import DIMENSION_FIELDS
        from meta.core.rule_trace_service import (
            DECISION_KINDS,
            SCOPE_DOWNSTREAM,
            SCOPE_EVALUATED,
            SCOPE_NOT_TRIGGERED,
            SOURCE_TYPES,
            TRACE_STAGES,
        )
        from meta.services.rule_simulate_service import CONFIG_MODES, MAX_CODES

        version = config.get('version')
        if version != SUPPORTED_VIEW_VERSION:
            raise RuleCatalogError(
                f'rule_center_view version 不受支持: {version!r}'
                f'（期望 {SUPPORTED_VIEW_VERSION}）')

        declared_sources: List[str] = []
        for entry in config.get('sources') or []:
            source_id = entry if isinstance(entry, str) else (entry or {}).get('id')
            if not source_id:
                raise RuleCatalogError('rule_center_view.sources 存在无 id 的条目')
            if source_id in declared_sources:
                raise RuleCatalogError(f'rule_center_view.sources 重复声明: {source_id}')
            declared_sources.append(str(source_id))
        missing = sorted(set(SOURCES) - set(declared_sources))
        extra = sorted(set(declared_sources) - set(SOURCES))
        if missing or extra or len(declared_sources) != len(SOURCES):
            raise RuleCatalogError(
                'rule_center_view.sources 与 RuleCatalogService.SOURCES 必须双向等值：'
                f'缺少 {missing}，多余 {extra}')

        options = config.get('filter_options') or {}
        for key, values in options.items():
            if key in DERIVED_FILTER_OPTIONS:
                raise RuleCatalogError(
                    f'filter_options.{key} 属服务端派生项，YAML 不得内联: {values}')
            if key not in STATIC_FILTER_OPTIONS:
                raise RuleCatalogError(f'filter_options 含未知筛选项: {key}')
            given = tuple(str(value) for value in (values or []))
            expected = STATIC_FILTER_OPTIONS[key]
            if given != expected:
                raise RuleCatalogError(
                    f'filter_options.{key} 值域不闭合：{list(given)} != {list(expected)}')

        column_labels = set(config.get('column_labels') or {})
        filter_labels = set(config.get('filter_labels') or {})
        if not column_labels:
            raise RuleCatalogError('rule_center_view 缺少 column_labels')
        if not filter_labels:
            raise RuleCatalogError('rule_center_view 缺少 filter_labels')

        tabs = config.get('tabs') or []
        if not tabs:
            raise RuleCatalogError('rule_center_view 缺少 tabs')

        seen_tabs = set()
        for tab in tabs:
            tab_id = tab.get('id')
            if not tab_id:
                raise RuleCatalogError('rule_center_view 存在无 id 的页签')
            if tab_id in seen_tabs:
                raise RuleCatalogError(f'rule_center_view 页签 id 重复: {tab_id}')
            seen_tabs.add(tab_id)

            kind = tab.get('kind') or 'table'
            if kind not in TAB_KINDS:
                raise RuleCatalogError(f'页签 {tab_id} 引用未知 kind: {kind}')
            for source in tab.get('sources') or []:
                if source not in SOURCES:
                    raise RuleCatalogError(f'页签 {tab_id} 引用了未知来源: {source}')
                if kind == 'table' and source in NOT_INSTRUMENTED:
                    raise RuleCatalogError(
                        f'页签 {tab_id} 要求数据，但来源 {source} 尚未接入'
                        '（not_instrumented 不得出现在表格页签）')
            for column in tab.get('columns') or []:
                if column not in column_labels:
                    raise RuleCatalogError(f'页签 {tab_id} 引用了未知列: {column}')
            for filter_key in tab.get('filters') or []:
                if filter_key not in FILTER_KEYS:
                    raise RuleCatalogError(f'页签 {tab_id} 引用了未实现筛选: {filter_key}')
                if filter_key not in filter_labels:
                    raise RuleCatalogError(f'页签 {tab_id} 的筛选 {filter_key} 缺少显示名')
            for action in tab.get('actions') or []:
                if action not in ACTIONS:
                    raise RuleCatalogError(f'页签 {tab_id} 引用了未知动作: {action}')

        for section in (config.get('detail') or {}).get('sections') or []:
            widget = section.get('widget')
            if widget and widget not in WIDGETS:
                raise RuleCatalogError(f'详情分区 {section.get("id")} 引用了未知 widget: {widget}')

        trace = config.get('trace') or {}
        scenarios = [str(item) for item in (trace.get('scenarios') or [])]
        if len(scenarios) != len(TRACE_SCENARIOS) or set(scenarios) != set(TRACE_SCENARIOS):
            raise RuleCatalogError(
                f'trace.scenarios 与 TRACE_SCENARIOS 不等值：{scenarios} != {list(TRACE_SCENARIOS)}')
        scenario_labels = set(trace.get('scenario_labels') or {})
        if scenario_labels != set(scenarios):
            raise RuleCatalogError('trace.scenario_labels 键集合必须与 trace.scenarios 等值')
        scenario_rules = set(trace.get('scenario_rules') or {})
        unknown_rules = sorted(scenario_rules - set(scenarios))
        if unknown_rules:
            raise RuleCatalogError(f'trace.scenario_rules 含未知场景: {unknown_rules}')
        stages = set(trace.get('stages') or {})
        if stages != set(TRACE_STAGES):
            raise RuleCatalogError('trace.stages 与 TRACE_STAGES 值域不等值')
        decisions = set(trace.get('decisions') or {})
        missing_decisions = sorted(set(DECISION_KINDS) - decisions)
        if missing_decisions:
            raise RuleCatalogError(f'trace.decisions 缺少决策文案: {missing_decisions}')
        kinds = set(trace.get('kinds') or {})
        missing_kinds = sorted(set(DECISION_KINDS.values()) - kinds)
        if missing_kinds:
            raise RuleCatalogError(f'trace.kinds 缺少归一类别: {missing_kinds}')
        factor_keys = [str(key) for key in (trace.get('factor_keys') or [])]
        if len(factor_keys) != len(DIMENSION_FIELDS) or set(factor_keys) != set(DIMENSION_FIELDS):
            raise RuleCatalogError(
                f'trace.factor_keys 与后端因子轴不等值：{factor_keys} != {list(DIMENSION_FIELDS)}')
        factor_labels = set(trace.get('factor_labels') or {})
        if factor_labels != set(factor_keys):
            raise RuleCatalogError('trace.factor_labels 键集合必须与 trace.factor_keys 等值')
        # 推导表单必须覆盖全部因子轴，否则用户无法覆盖某些因子（spec §13 F-13-12）
        tab_fields = [str(field) for field in (trace.get('tab') or {}).get('fields') or []]
        unknown_tab_fields = sorted(set(tab_fields) - column_labels)
        if unknown_tab_fields:
            raise RuleCatalogError(
                f'trace.tab.fields 含未声明显示名的字段: {unknown_tab_fields}')
        missing_tab_factors = sorted(set(factor_keys) - set(tab_fields))
        if missing_tab_factors:
            raise RuleCatalogError(
                f'trace.tab.fields 缺少因子轴字段: {missing_tab_factors}')
        scopes = set(trace.get('scopes') or {})
        if scopes != {SCOPE_EVALUATED, SCOPE_NOT_TRIGGERED, SCOPE_DOWNSTREAM}:
            raise RuleCatalogError('trace.scopes 与后端 scope_of 取值不等值')
        source_types = set(trace.get('source_types') or {})
        if source_types != set(SOURCE_TYPES):
            raise RuleCatalogError('trace.source_types 与后端命中链 source.type 不等值')

        simulate = config.get('simulate') or {}
        modes = [str(mode) for mode in (simulate.get('config_modes') or [])]
        if len(modes) != len(CONFIG_MODES) or set(modes) != set(CONFIG_MODES):
            raise RuleCatalogError(
                f'simulate.config_modes 与 CONFIG_MODES 不等值：{modes} != {list(CONFIG_MODES)}')
        if simulate.get('max_codes') != MAX_CODES:
            raise RuleCatalogError(
                f'simulate.max_codes 与 MAX_CODES 不等值：{simulate.get("max_codes")} != {MAX_CODES}')
        # 试算表单同样必须覆盖全部因子轴，口径与 trace 一致（spec §13 F-13-12）
        simulate_fields = [str(field) for field in (simulate.get('fields') or [])]
        unknown_simulate_fields = sorted(set(simulate_fields) - column_labels)
        if unknown_simulate_fields:
            raise RuleCatalogError(
                f'simulate.fields 含未声明显示名的字段: {unknown_simulate_fields}')
        missing_simulate_factors = sorted(set(factor_keys) - set(simulate_fields))
        if missing_simulate_factors:
            raise RuleCatalogError(
                f'simulate.fields 缺少因子轴字段: {missing_simulate_factors}')

    # -- 目录 ----------------------------------------------------------

    def _collect(self, include_draft: bool = False) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
        items: List[Dict[str, Any]] = []
        status: Dict[str, str] = {}

        # YAML 规则只跑一次，同时服务 bo_yaml 与 validation 两个逻辑来源
        bo_items: List[Dict[str, Any]] = []
        for source, adapter in _ADAPTERS.items():
            if source in ('bo_yaml', 'validation'):
                continue
            try:
                source_items = adapter(include_draft=include_draft)
            except Exception as exc:  # noqa: BLE001
                logger.warning('[rule_catalog] 来源 %s 读取失败: %s', source, exc)
                status[source] = f'error: {exc}'
                continue
            status[source] = 'ok'
            items.extend(source_items)

        try:
            bo_items = _bo_yaml_descriptors(include_draft=include_draft)
            status['bo_yaml'] = 'ok'
            for logical, carrier in SOURCE_CARRIERS.items():
                if carrier == 'bo_yaml':
                    status[logical] = 'ok'
        except Exception as exc:  # noqa: BLE001
            logger.warning('[rule_catalog] 来源 bo_yaml 读取失败: %s', exc)
            status['bo_yaml'] = f'error: {exc}'
            for logical, carrier in SOURCE_CARRIERS.items():
                if carrier == 'bo_yaml':
                    status[logical] = f'error: {exc}'

        # 每个已声明来源都必须有状态条目（sources 键集合与 SOURCES 双向等值）：
        # 有 adapter 的已写入 ok/error；无读取入口的（如已注册但尚未接目录
        # adapter 的 contract_clause）如实标记 not_instrumented。
        for source in SOURCES:
            status.setdefault(source, 'not_instrumented')

        items.extend(bo_items)
        items.sort(key=lambda d: (d['source'], d['rule_key']))
        return items, status

    def list_rules(
        self,
        sources: Optional[List[str]] = None,
        rule_type: Optional[str] = None,
        configurable: Optional[bool] = None,
        status: Optional[str] = None,
        keyword: Optional[str] = None,
        domain: Optional[str] = None,
        bo: Optional[str] = None,
        layer: Optional[str] = None,
        # [规则模型 M7-2 2026-11-12] 治理字段筛选（FILTER_KEYS 已声明但未落地）
        severity: Optional[str] = None,
        enabled: Optional[bool] = None,
        # [规则中心 UI 下沉 2026-11-17] 维度筛选下沉：前端只透传，不再本地过滤
        scope_bo: Optional[str] = None,
        source_bo: Optional[str] = None,
        target_bo: Optional[str] = None,
        document_type: Optional[str] = None,
        line_type: Optional[str] = None,
        item_group: Optional[str] = None,
        include_draft: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        self._validate_filters(sources, rule_type, status, layer, severity)
        items, source_status = self._collect(include_draft=include_draft)

        if sources:
            wanted = set(sources)
            items = [
                item for item in items
                if item['source'] in wanted or wanted.intersection(item['source_tags'])
            ]
        if rule_type:
            items = [item for item in items if item['rule_type'] == rule_type]
        if configurable is not None:
            items = [item for item in items if item['configurable'] is configurable]
        if status:
            items = [item for item in items if item['status'] == status]
        if domain:
            items = [
                item for item in items
                if str(item['factors'].get('domain') or '') == domain
            ]
        if bo:
            items = [item for item in items if item['scope_bo'] == bo]
        if layer:
            items = [item for item in items if item['layer'] == layer]
        # [规则中心 UI 下沉 2026-11-17] 维度筛选：scope_bo 在顶层，其余在 factors/detail
        if scope_bo:
            items = [
                item for item in items
                if str(item.get('scope_bo') or '') == scope_bo
            ]
        for key, value in (('source_bo', source_bo), ('target_bo', target_bo),
                           ('document_type', document_type),
                           ('line_type', line_type),
                           ('item_group', item_group)):
            if not value:
                continue
            items = [
                item for item in items
                if str(_dimension_value(item, key) or '') == value
            ]
        # [规则模型 M7-2 2026-11-12] severity 为空的行不匹配任何非空筛选值
        # （未声明 ≠ 任何具体严重度，不能凭筛选值把它捞出来）。
        if severity:
            items = [
                item for item in items
                if str(item.get('severity') or '') == severity
            ]
        if enabled is not None:
            items = [
                item for item in items
                if item.get('enabled') is enabled
            ]
        if keyword:
            needle = keyword.lower()
            items = [
                item for item in items
                if needle in item['rule_key'].lower()
                or needle in str(item['name']).lower()
                or needle in str(item['scope_bo']).lower()
            ]

        total = len(items)
        limit = max(1, min(int(limit or 50), 500))
        offset = max(0, int(offset or 0))
        page = items[offset:offset + limit]

        return {
            'items': page,
            'total': total,
            'limit': limit,
            'offset': offset,
            'sources': source_status,
            'not_instrumented': list(NOT_INSTRUMENTED),
            'degraded': any(
                str(value).startswith('error') for value in source_status.values()),
        }

    # -- 健康检查 ------------------------------------------------------

    def capabilities(self) -> Dict[str, Any]:
        """场景 / 载体解释与模拟能力矩阵（M3 统一登记，只读派生）。"""
        from meta.core.rule_scenarios import (
            SCENARIOS,
            scenario_capability,
            source_capabilities,
        )

        return {
            'scenarios': [scenario_capability(spec) for spec in SCENARIOS],
            'sources': [
                dict(value) for _, value in sorted(
                    source_capabilities().items())
            ],
        }

    def list_health(self) -> Dict[str, Any]:
        """聚合规则声明校验结果（health 页签，R-A10）。

        口径：``validate_all()`` 实时结果 + yaml_loader 加载期缓存，
        按 (code, object_type, message) 去重后聚合为「检查项 × 对象」行；
        另附 ``unique`` 疑似重叠 WARNING 报告与能力矩阵。
        """
        from meta.core.rule_declaration_validator import (
            validate_all,
            validate_hit_policy_warnings,
        )
        from meta.core.rule_hit_policy import OVERLAP_BLOCKING_CODES
        from meta.core.yaml_loader import get_declaration_errors

        errors: List[Any] = list(validate_all())
        for cached in (get_declaration_errors() or {}).values():
            errors.extend(cached or [])
        overlap_warnings = [
            {
                'code': str(getattr(item, 'code', '') or ''),
                'object_type': str(getattr(item, 'object_type', '') or ''),
                'message': str(getattr(item, 'message', '') or ''),
            }
            for item in validate_hit_policy_warnings()
        ]

        # 加载期默认只告警；严格模式下同一批问题即为错误
        severity = (
            'error'
            if os.environ.get('RULE_DECLARATION_STRICT', '0').strip() == '1'
            else 'warning'
        )
        grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
        seen = set()
        for error in errors:
            code = str(getattr(error, 'code', '') or 'UNKNOWN')
            object_type = str(getattr(error, 'object_type', '') or '')
            message = str(getattr(error, 'message', '') or '')
            signature = (code, object_type, message)
            if signature in seen:
                continue
            seen.add(signature)
            item = grouped.get((code, object_type))
            if item is None:
                item_severity = (
                    'error' if code in OVERLAP_BLOCKING_CODES else severity)
                item = {
                    'check_key': code,
                    'label': object_type or '-',
                    'severity': item_severity,
                    'finding_count': 0,
                    'sample': message,
                    'message': message,
                }
                grouped[(code, object_type)] = item
            item['finding_count'] += 1

        items = sorted(grouped.values(),
                       key=lambda entry: (entry['check_key'], entry['label']))
        effective_severity = (
            'error' if any(item.get('severity') == 'error' for item in items)
            else severity)
        return {
            'items': items,
            'total': len(items),
            'finding_total': len(errors),
            'severity': effective_severity,
            'overlap_warnings': overlap_warnings,
            'overlap_warning_total': len(overlap_warnings),
            'capabilities': self.capabilities(),
        }

    @staticmethod
    def _validate_filters(
        sources: Optional[List[str]],
        rule_type: Optional[str],
        status: Optional[str],
        layer: Optional[str],
        severity: Optional[str] = None,
    ) -> None:
        """请求期筛选值必须落在声明值域内，非法值报错而不是静默返回空列表。"""
        if sources:
            unknown = sorted(set(sources) - set(SOURCES))
            if unknown:
                raise RuleFilterError(f'未知 sources 取值: {unknown}；可选 {list(SOURCES)}')
        if rule_type and rule_type not in RULE_TYPES:
            raise RuleFilterError(
                f'未知 rule_type 取值: {rule_type!r}；可选 {list(RULE_TYPES)}')
        if status and status not in STATIC_FILTER_OPTIONS['status']:
            raise RuleFilterError(
                f'未知 status 取值: {status!r}；'
                f'可选 {list(STATIC_FILTER_OPTIONS["status"])}')
        if layer and layer not in ('L1', 'L2', 'L3'):
            raise RuleFilterError(f'未知 layer 取值: {layer!r}；可选 L1 / L2 / L3')
        # [规则模型 M7-2 2026-11-12] severity 值域与 STATIC_FILTER_OPTIONS 同源
        if severity and severity not in STATIC_FILTER_OPTIONS['severity']:
            raise RuleFilterError(
                f'未知 severity 取值: {severity!r}；'
                f'可选 {list(STATIC_FILTER_OPTIONS["severity"])}')

    def get_rule(self, rule_key: str) -> Optional[Dict[str, Any]]:
        # 详情/发布流需要能看到草稿行
        items, _ = self._collect(include_draft=True)
        for item in items:
            if item['rule_key'] == rule_key:
                item['available_actions'] = self._available_actions(item)
                return item
        return None

    @staticmethod
    def _available_actions(item: Dict[str, Any]) -> Dict[str, Any]:
        """详情动作可用性由后端判定（前端只渲染）。

        口径：
            edit_config  可配置来源 + 有发布目标
            publish      最新一条历史为 SAVE 且带 draft_id
            rollback     历史中存在 PUBLISH
        历史读取失败时降级为 False（不阻断详情）。
        """
        from meta.core.rule_targets import target_for_rule_key

        actions: Dict[str, Any] = {
            'edit_config': False,
            'publish': False,
            'rollback': False,
            'reasons': {},
        }
        target = target_for_rule_key(str(item.get('rule_key') or ''))
        actions['edit_config'] = bool(item.get('configurable') and target)
        if not target:
            actions['reasons'] = {
                'edit_config': 'not_configurable',
                'publish': 'not_configurable',
                'rollback': 'not_configurable',
            }
            return actions

        try:
            from meta.services.rule_config_publish_service import (
                get_rule_config_publish_service,
            )
            history = get_rule_config_publish_service().history(
                target=target, rule_key=str(item['rule_key']), limit=50)
            rows = history.get('items') or []
        except Exception as exc:  # noqa: BLE001 - 历史不可读不应阻断详情
            logger.warning('[rule_catalog] 读取配置历史失败 %s: %s',
                           item.get('rule_key'), exc)
            actions['reasons'] = {'publish': 'unavailable',
                                  'rollback': 'unavailable'}
            return actions

        latest = rows[0] if rows else None
        actions['publish'] = bool(
            latest
            and latest.get('action') == 'SAVE'
            and (latest.get('extra') or {}).get('draft_id')
        )
        actions['rollback'] = any(
            row.get('action') == 'PUBLISH' for row in rows)
        if not actions['publish']:
            actions['reasons']['publish'] = 'no_draft'
        if not actions['rollback']:
            actions['reasons']['rollback'] = 'no_published_version'
        return actions

    def invalidate(self) -> None:
        """失效进程内视图元数据缓存（发布 / 回滚后目录需立即反映新态）。"""
        self._view_config = None


_default_service: Optional[RuleCatalogService] = None


def get_rule_catalog_service() -> RuleCatalogService:
    global _default_service
    if _default_service is None:
        _default_service = RuleCatalogService()
    return _default_service