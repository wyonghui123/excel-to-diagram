# -*- coding: utf-8 -*-
"""集成出站路由求值（spec-rule-model-platform-expansion §6 / P1-5）。

输入：一次变更事件 + ``meta/integrations/integration_routes.yaml`` 声明的规则。
输出：:class:`IntegrationRoutePlan`（命中规则 → 投递目标；未命中 → skip 原因）。

约束（§6.4 / §6.7 / §6.8）：
    · 纯函数：不落库、不投递、不改事件状态；
    · ``hit_policy=all``：同一事件可扇出到多个目标，排序 ``(priority DESC,
      rule_key ASC)`` 保证确定性，按 ``(connection_id, endpoint)`` 去重（G-4）；
    · 未命中原因走闭集 :data:`ROUTE_SKIP_REASONS`（G-5）；
    · ``payload.map`` 源路径取不到值 ⇒ 该规则 ``mapping_incomplete``，不投递
      半成品报文（G-9）；
    · ``target.connection`` 必须能解析到 ``integration_connection``；
      URL / 密钥 / 收件人的唯一真源在连接元数据（§6.8）。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from meta.core import rule_predicate
from meta.core.change_event_types import normalize as normalize_event_type
from meta.core.condition_converter import (
    ConditionParseError,
    validate_condition_text,
)
from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.rule_decisions import (
    DecisionError,
    IntegrationRouteDecision,
    RouteTarget,
)
from meta.core.rule_scenarios import get_scenario

logger = logging.getLogger(__name__)

#: 未命中 / 未投递原因闭集（G-5）；``mapping_incomplete`` 属终态失败，单列。
ROUTE_SKIP_REASONS = (
    'no_rule_matched',
    'condition_false',
    'rule_disabled',
    'target_unresolved',
    'duplicate_suppressed',
    'effectivity_expired',
    'event_schema_mismatch',
)

#: 映射缺键 ⇒ 终态失败（G-9），不投递部分报文
MAPPING_INCOMPLETE = 'mapping_incomplete'

DECISION_ROUTE = 'route'
DEFAULT_METHOD = 'POST'
#: 场景未声明 order_by 时的兜底排序键
DEFAULT_ORDER_BY = ('priority', 'rule_key')

#: 求值结果里的规则状态（explain / 试算可直接展示）
STATUS_HIT = 'hit'
STATUS_NOT_MATCHED = 'not_matched'
STATUS_DISABLED = 'disabled'
STATUS_NOT_EFFECTIVE = 'not_effective'
STATUS_EVENT_MISMATCH = 'event_mismatch'
STATUS_TARGET_UNRESOLVED = 'target_unresolved'
STATUS_MAPPING_INCOMPLETE = MAPPING_INCOMPLETE
STATUS_DUPLICATE = 'duplicate'
STATUS_INVALID_CONDITION = 'invalid_condition'
STATUS_INVALID_RULE = 'invalid_rule'

_MISSING = object()
_LOGIC_KEYS = ('and', 'or', 'not')


@dataclass
class IntegrationRoutePlan:
    """一次事件的路由求值结论（可 dry-run，不写任何状态）。"""

    matched: bool = False
    targets: List[Dict[str, Any]] = field(default_factory=list)
    decisions: Tuple[IntegrationRouteDecision, ...] = ()
    skip_reason: Optional[str] = None
    evaluations: List[Dict[str, Any]] = field(default_factory=list)
    duplicates: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'matched': self.matched,
            'targets': [dict(item) for item in self.targets],
            'decisions': [item.as_dict() for item in self.decisions],
            'skip_reason': self.skip_reason,
            'evaluations': [dict(item) for item in self.evaluations],
            'duplicates': [dict(item) for item in self.duplicates],
        }


# ------------------------------------------------------------------ 事件上下文
def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _event_names_of(event: Mapping[str, Any]) -> set:
    """事件名候选集：兼容 event_name（规则词表）与 event_type（canonical 词表）。"""
    names = set()
    raw = str(event.get('event_name') or event.get('event_type') or '').strip()
    if raw:
        names.add(raw.lower())
    canonical = normalize_event_type(raw or event.get('event_type'))
    if canonical:
        names.add(canonical)
    # change_events 落库为 state_changed；规则词表登记为 bo.status_changed。
    if 'state_changed' in names:
        names.add(BO_STATUS_CHANGED)
    return names


def _route_record(event: Mapping[str, Any]) -> Dict[str, Any]:
    """把事件铺平成求值行：同时提供 ``new.x`` / ``old.x`` 与裸字段。"""
    record: Dict[str, Any] = {}
    for prefix, key in (('old', 'old_values'), ('new', 'new_values')):
        values = event.get(key)
        if not isinstance(values, Mapping):
            continue
        for name, value in values.items():
            record[name] = value
            record['%s.%s' % (prefix, name)] = value
    # payload 是 new_data 的投影：裸字段按通知场景语义覆盖，``new.x`` 仅做缺失回落
    payload = event.get('payload')
    if isinstance(payload, Mapping):
        for name, value in payload.items():
            record[name] = value
            record.setdefault('new.%s' % name, value)
    changed = event.get('changed_fields')
    if changed is not None:
        record['changed_fields'] = (
            list(changed) if isinstance(changed, (list, tuple)) else changed)
    for name, value in event.items():
        if name in ('old_values', 'new_values', 'payload', 'changed_fields'):
            continue
        if not isinstance(value, (dict, list, tuple)):
            record.setdefault(name, value)
    return record


def _lookup_source(event: Mapping[str, Any], path: str) -> Any:
    """按 ``new./old.`` 路径取源值；取不到返回哨兵 ``_MISSING``（G-9）。"""
    if not isinstance(path, str) or '.' not in path:
        return _MISSING
    bucket, name = path.split('.', 1)
    if bucket == 'new':
        # new_values 优先；payload 是 new_data 的投影，可作为回落来源
        for key in ('new_values', 'payload'):
            values = event.get(key)
            if isinstance(values, Mapping) and name in values:
                return values[name]
        return _MISSING
    if bucket == 'old':
        values = event.get('old_values')
        if isinstance(values, Mapping) and name in values:
            return values[name]
    return _MISSING


# ------------------------------------------------------------------ 条件解析
def _text_nodes(conditions) -> List[Dict[str, Any]]:
    """``[{field, op, value}]`` → 谓词节点（复用 rule_predicate 唯一求值器）。"""
    nodes: List[Dict[str, Any]] = []
    for condition in conditions or []:
        node: Dict[str, Any] = {
            'field_id': condition.get('field'),
            'operator': condition.get('op'),
        }
        value = condition.get('value')
        if isinstance(value, (list, tuple)):
            node['value_json'] = json.dumps(list(value))
        elif isinstance(value, bool) or value is None:
            node['value_text'] = value
        elif isinstance(value, (int, float)):
            node['value_number'] = value
        else:
            node['value_text'] = value
        nodes.append(node)
    return nodes


def _convert_node(node: Any) -> Any:
    if isinstance(node, str):
        return _text_nodes(validate_condition_text(node))
    if isinstance(node, Mapping):
        for logic in _LOGIC_KEYS:
            if logic in node:
                children = node.get(logic)
                if not isinstance(children, (list, tuple)):
                    children = [children]
                return {'logic': logic,
                        'children': [_convert_node(item) for item in children]}
        # YAML 原子形态 {field, op, value} → 谓词节点 {field_id, operator, ...}
        if 'value' in node and ('field' in node or 'field_id' in node):
            return _text_nodes([{
                'field': node.get('field', node.get('field_id')),
                'op': node.get('op', node.get('operator')),
                'value': node.get('value'),
            }])[0]
        return dict(node)
    return node


def _condition_nodes(raw: Any) -> Any:
    """条件声明 → 谓词节点。

    支持三种形态：DSL 文本（``"new.status = 'confirmed'"``）、谓词节点
    （``{field, op, value}`` / ``{children, logic}``）、``and/or/not`` 组合。
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        return _text_nodes(validate_condition_text(text)) if text else None
    if isinstance(raw, (list, tuple)):
        return [_convert_node(item) for item in raw]
    if isinstance(raw, Mapping):
        return _convert_node(raw) if raw else None
    return None


# ------------------------------------------------------------------ 规则元数据
def _rule_trigger(rule: Mapping[str, Any]) -> Mapping[str, Any]:
    return _as_mapping(rule.get('trigger'))


def _rule_object_type(rule: Mapping[str, Any]) -> str:
    return str(rule.get('object_type')
               or _rule_trigger(rule).get('object_type') or '').strip()


def _priority(rule: Mapping[str, Any]) -> int:
    try:
        return int(rule.get('priority') or 0)
    except (TypeError, ValueError):
        return 0


def _sort_key(rule: Mapping[str, Any],
              order_by: Tuple[str, ...]) -> Tuple[Any, ...]:
    """排序键从 ScenarioSpec.order_by 取（F-6）；priority 高者先，其余升序。"""
    key: List[Any] = []
    for name in order_by:
        if name == 'priority':
            key.append(-_priority(rule))
        else:
            key.append(str(rule.get(name) or ''))
    return tuple(key)


def _order_by() -> Tuple[str, ...]:
    spec = get_scenario('integration_route')
    return tuple(spec.order_by) if spec and spec.order_by else DEFAULT_ORDER_BY


def _enabled(rule: Mapping[str, Any]) -> bool:
    value = rule.get('enabled', True)
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def _in_effect(rule: Mapping[str, Any], today: str) -> bool:
    start = str(rule.get('effective_from') or '')
    end = str(rule.get('effective_to') or '')
    if start and start > today:
        return False
    if end and end < today:
        return False
    return True


def _payload_mapping(rule: Mapping[str, Any]) -> Mapping[str, Any]:
    mapping = _as_mapping(rule.get('payload')).get('map')
    return mapping if isinstance(mapping, Mapping) else {}


# ------------------------------------------------------------------ 依赖装配
def _load_rules() -> List[Dict[str, Any]]:
    try:
        from meta.core.integration_route_registry import get_integration_routes
        return [dict(item) for item in get_integration_routes().rules]
    except Exception as exc:  # noqa: BLE001 - 载体不可用时不路由（fail-open）
        logger.warning('[integration_route] 载体加载失败，本次不路由: %s', exc)
        return []


def _connection_lookup(data_source) -> Optional[Callable[[str], Any]]:
    if data_source is None:
        return None
    try:
        from meta.services.integration_connection_service import (
            IntegrationConnectionService,
        )
        return IntegrationConnectionService(data_source).get_by_code
    except Exception as exc:  # noqa: BLE001
        logger.warning('[integration_route] 连接服务不可用: %s', exc)
        return None


def _resolve_connection(code: str,
                        lookup: Optional[Callable[[str], Any]]
                        ) -> Optional[Mapping[str, Any]]:
    if not code or lookup is None:
        return None
    try:
        row = lookup(code)
    except Exception as exc:  # noqa: BLE001 - 连接查询失败按未解析处理
        logger.warning('[integration_route] 连接 %r 查询失败: %s', code, exc)
        return None
    return row if isinstance(row, Mapping) else None


# ------------------------------------------------------------------ 目标与结论
def _build_target(rule_key: str, connection: Mapping[str, Any],
                  endpoint: str, method: str) -> Dict[str, Any]:
    """dispatcher 可直接消费的投递目标（无订阅行，按 recipient_key 落库）。"""
    return {
        'id': None,
        'rule_id': rule_key,
        'channel': 'webhook',
        'connection_id': int(connection['id']),
        'connection': str(connection.get('code') or ''),
        'endpoint_path': endpoint,
        'method': method,
        'target_type': 'system',
        'recipient_key': 'rule:%s' % rule_key,
    }


def _build_decision(rule: Mapping[str, Any], connection_code: str,
                    endpoint: str, method: str, payload_keys: List[str],
                    explain: List[Dict[str, Any]],
                    event: Mapping[str, Any]) -> IntegrationRouteDecision:
    idempotency: Dict[str, Any] = {}
    event_key = event.get('id')
    if event_key is None:
        event_key = event.get('event_id')
    if event_key is not None:
        idempotency['key'] = str(event_key)
    ttl = _as_mapping(rule.get('idempotency')).get('ttl_hours')
    if ttl is not None:
        idempotency['ttl_hours'] = ttl
    policy = _as_mapping(rule.get('failure_policy'))
    return IntegrationRouteDecision(
        decision=DECISION_ROUTE,
        rule_key=str(rule.get('rule_key') or ''),
        targets=(RouteTarget(connection_code, endpoint, method),),
        payload_keys=tuple(payload_keys),
        failure_action=str(policy.get('then') or ''),
        explain=tuple(explain),
        idempotency=idempotency or None,
    )


def _skip_reason(evaluations: List[Dict[str, Any]]) -> str:
    """未产出目标时选一个最有信息量的闭集原因（G-5）。"""
    statuses = [item.get('status') for item in evaluations]
    if not statuses:
        return 'no_rule_matched'
    if STATUS_DISABLED in statuses:
        return 'rule_disabled'
    if STATUS_NOT_EFFECTIVE in statuses:
        return 'effectivity_expired'
    if STATUS_NOT_MATCHED in statuses or STATUS_INVALID_CONDITION in statuses:
        return 'condition_false'
    if STATUS_MAPPING_INCOMPLETE in statuses:
        return MAPPING_INCOMPLETE
    if STATUS_TARGET_UNRESOLVED in statuses:
        return 'target_unresolved'
    if STATUS_DUPLICATE in statuses:
        return 'duplicate_suppressed'
    return 'no_rule_matched'


# ------------------------------------------------------------------ public
def evaluate(event: Mapping[str, Any], *,
             rules: Optional[List[Any]] = None,
             data_source: Any = None,
             connection_lookup: Optional[Callable[[str], Any]] = None,
             today: Optional[str] = None) -> IntegrationRoutePlan:
    """对单个事件求值集成路由规则（纯读，不产生副作用）。"""
    event = dict(event or {})
    object_type = str(event.get('object_type') or '').strip()
    event_names = _event_names_of(event)
    record = _route_record(event)
    today_text = today or date.today().isoformat()
    if rules is None:
        rules = _load_rules()
    if connection_lookup is None:
        connection_lookup = _connection_lookup(data_source)

    evaluations: List[Dict[str, Any]] = []
    targets: List[Dict[str, Any]] = []
    decisions: List[IntegrationRouteDecision] = []
    duplicates: List[Dict[str, Any]] = []
    seen_targets: Dict[Tuple[int, str], str] = {}
    condition_matched = False

    order_by = _order_by()
    for rule in sorted(
            (item for item in rules if isinstance(item, Mapping)),
            key=lambda item: _sort_key(item, order_by)):
        if _rule_object_type(rule) != object_type:
            continue
        rule_key = str(rule.get('rule_key') or '')
        trigger = _rule_trigger(rule)
        base: Dict[str, Any] = {
            'rule_key': rule_key,
            'priority': _priority(rule),
            'explain': [],
        }
        rule_event = str(trigger.get('event_name') or '').strip()
        if (rule_event.lower() not in event_names
                and normalize_event_type(rule_event) not in event_names):
            base['status'] = STATUS_EVENT_MISMATCH
            evaluations.append(base)
            continue
        if not _enabled(rule):
            base['status'] = STATUS_DISABLED
            evaluations.append(base)
            continue
        if not _in_effect(rule, today_text):
            base['status'] = STATUS_NOT_EFFECTIVE
            evaluations.append(base)
            continue
        try:
            nodes = _condition_nodes(trigger.get('condition'))
        except ConditionParseError as exc:
            base['status'] = STATUS_INVALID_CONDITION
            base['reason'] = str(exc)
            evaluations.append(base)
            continue
        result = rule_predicate.evaluate(record, nodes)
        base['explain'] = result.explain
        if not result.passed:
            base['status'] = STATUS_NOT_MATCHED
            evaluations.append(base)
            continue
        condition_matched = True

        target = _as_mapping(rule.get('target'))
        connection_code = str(target.get('connection') or '').strip()
        endpoint = str(target.get('endpoint') or '').strip()
        method = (str(target.get('method') or DEFAULT_METHOD).strip().upper()
                  or DEFAULT_METHOD)
        connection = _resolve_connection(connection_code, connection_lookup)
        if not connection or connection.get('id') is None:
            base['status'] = STATUS_TARGET_UNRESOLVED
            base['reason'] = '连接 %r 未登记或已删除' % connection_code
            evaluations.append(base)
            continue

        mapping = _payload_mapping(rule)
        missing = sorted(
            str(key) for key, path in mapping.items()
            if _lookup_source(event, path) is _MISSING)
        if missing:
            base['status'] = STATUS_MAPPING_INCOMPLETE
            base['reason'] = 'payload.map 源字段缺失: %s' % ', '.join(missing)
            evaluations.append(base)
            continue

        dedupe_key = (int(connection['id']), endpoint)
        if dedupe_key in seen_targets:
            base['status'] = STATUS_DUPLICATE
            duplicates.append({
                'rule_key': rule_key,
                'duplicate_of': seen_targets[dedupe_key],
                'connection': connection_code,
                'endpoint': endpoint,
                'reason': 'duplicate_suppressed',
            })
            evaluations.append(base)
            continue

        try:
            decision = _build_decision(
                rule, connection_code, endpoint, method,
                [str(key) for key in mapping], base['explain'], event)
        except DecisionError as exc:
            base['status'] = STATUS_INVALID_RULE
            base['reason'] = str(exc)
            evaluations.append(base)
            continue

        seen_targets[dedupe_key] = rule_key
        base['status'] = STATUS_HIT
        evaluations.append(base)
        targets.append(_build_target(rule_key, connection, endpoint, method))
        decisions.append(decision)

    return IntegrationRoutePlan(
        matched=condition_matched,
        targets=targets,
        decisions=tuple(decisions),
        skip_reason=None if decisions else _skip_reason(evaluations),
        evaluations=evaluations,
        duplicates=duplicates,
    )
