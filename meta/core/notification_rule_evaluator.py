# -*- coding: utf-8 -*-
"""通知路由规则求值（spec-rule-model §13.5 / M8-2）。

输入一个变更事件 + 业务对象上的 ``source_tags`` 含 ``notification`` 的
``type: trigger`` 规则，输出 :class:`NotificationDecision`：

    matched / send / channels / recipients / template / dedupe_key / explain

本模块只做**决策**，不落库、不投递、不改事件状态。收件人解析为空时
fail-closed（``send=False`` + ``suppress_reason='recipient_unresolved'``），
禁止回退管理员。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

from meta.core import actor_directory, rule_predicate
from meta.core.change_event_types import normalize as normalize_event_type
from meta.core.condition_converter import ConditionParseError, validate_condition_text
from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.models import registry

logger = logging.getLogger(__name__)

# 枚举唯一事实源：meta/core/notification_contract.py（spec §13 / M8）
from meta.core.notification_contract import (  # noqa: F401
    DEFAULT_CHANNEL,
    DELIVERY_CHANNELS,
    DEDUPE_MODES,
    NOTIFICATION_TAG,
    RECIPIENT_KINDS,
    SUPPRESS_REASONS,
)
from meta.core.coercion import as_int
from meta.core.tenant_sql_guard import tenant_condition


def _rule_type_of(rule: Any) -> str:
    value = getattr(rule, 'rule_type', None)
    return str(getattr(value, 'value', value) or '').lower()


def _event_name_of(event: Mapping[str, Any]) -> str:
    raw = event.get('event_name') or event.get('event_type')
    return str(raw or '').strip()


def _event_names_of(event: Mapping[str, Any]) -> set:
    """事件名候选集：兼容 event_name（规则词表）与 event_type（canonical 词表）。"""
    names = set()
    raw_name = _event_name_of(event)
    if raw_name:
        names.add(raw_name.lower())
    canonical = normalize_event_type(event.get('event_type') or raw_name)
    if canonical:
        names.add(canonical)
    # change_events 落库为 state_changed；规则词表登记为 bo.status_changed。
    if 'state_changed' in names:
        names.add(BO_STATUS_CHANGED)
    return names


def _condition_record(event: Mapping[str, Any]) -> Dict[str, Any]:
    """把事件里的旧值 / 新值 / payload 铺平成条件求值行。"""
    record: Dict[str, Any] = {}
    for key in ('record', 'old_values', 'new_values', 'payload'):
        value = event.get(key)
        if isinstance(value, Mapping):
            record.update(value)
    for key, value in event.items():
        if key in ('record', 'old_values', 'new_values', 'payload'):
            continue
        if not isinstance(value, (dict, list, tuple)):
            record.setdefault(key, value)
    return record


def _to_predicate_nodes(conditions: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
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


def _rule_priority(rule: Any) -> int:
    try:
        return int(getattr(rule, 'priority', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _in_effect(rule: Any, today: str) -> bool:
    start = str(getattr(rule, 'effective_from', '') or '')
    end = str(getattr(rule, 'effective_to', '') or '')
    if start and start > today:
        return False
    if end and end < today:
        return False
    return True


def iter_notification_rules(object_type: str) -> List[Any]:
    """业务对象上登记为通知路由的 trigger 规则（未做排序）。"""
    meta_object = registry.get(object_type) if object_type else None
    rules = list(getattr(meta_object, 'rules', None) or []) if meta_object else []
    return [
        rule for rule in rules
        if NOTIFICATION_TAG in (getattr(rule, 'source_tags', None) or [])
        and _rule_type_of(rule) == 'trigger'
    ]


def _sorted_rules(rules: Iterable[Any]) -> List[Any]:
    """治理顺序：priority DESC, effective_from DESC, id DESC（spec §13.9）。"""
    return sorted(
        rules,
        key=lambda rule: (
            _rule_priority(rule),
            str(getattr(rule, 'effective_from', '') or ''),
            str(getattr(rule, 'id', '') or ''),
        ),
        reverse=True,
    )


def _default_role_resolver(role_code: Any, data_source=None) -> List[int]:
    """角色码 → 在职用户 id（permission_sets / user_permission_sets）。

    表结构差异或查询异常一律返回空列表：由上层按 fail-closed 处理，
    不允许静默回退到管理员或全量用户。
    """
    code = str(role_code or '').strip()
    if not code:
        return []
    if data_source is None:
        from meta.core.datasource import get_platform_data_source
        data_source = get_platform_data_source()
    ups_clause, ups_params = tenant_condition(
        'user_permission_sets', data_source, column_prefix='ups.')
    u_clause, u_params = tenant_condition(
        'users', data_source, column_prefix='u.')
    extra = ''
    if ups_clause:
        extra += ' AND ' + ups_clause
    if u_clause:
        extra += ' AND ' + u_clause
    sql = (
        'SELECT u.id FROM permission_sets r '
        'JOIN user_permission_sets ups ON ups.permission_set_id = r.id '
        'JOIN users u ON u.id = ups.user_id '
        'WHERE r.code = ? AND (u.status IS NULL '
        "OR u.status NOT IN ('inactive', 'disabled', 'deleted'))" + extra
    )
    try:
        cursor = data_source.execute(sql, [code] + ups_params + u_params)
        rows = cursor.fetchall() if cursor is not None else []
    except Exception as exc:  # 表缺失 / 结构差异：fail-closed
        logger.warning('[notification] 角色 %r 解析失败：%s', code, exc)
        return []
    user_ids: List[int] = []
    for row in rows or []:
        user_id = as_int(row[0] if not isinstance(row, Mapping) else row.get('id'))
        if user_id is not None:
            user_ids.append(user_id)
    return user_ids


def _record_user(record: Mapping[str, Any], *keys: str) -> Optional[int]:
    for key in keys:
        user_id = as_int(record.get(key))
        if user_id is not None:
            return user_id
    return None


def _record_followers(record: Mapping[str, Any]) -> List[int]:
    raw = record.get('follower_ids')
    if raw is None:
        raw = record.get('followers')
    if isinstance(raw, str):
        raw = [item for item in raw.split(',') if item.strip()]
    if not isinstance(raw, (list, tuple, set)):
        return []
    user_ids: List[int] = []
    for item in raw:
        user_id = as_int(item)
        if user_id is not None:
            user_ids.append(user_id)
    return user_ids


def resolve_recipients(
        recipients: Iterable[Mapping[str, Any]],
        record: Mapping[str, Any],
        data_source=None,
        role_resolver: Optional[Callable[[Any, Any], List[int]]] = None,
        actor_validator: Optional[Callable[[Any, Any], Any]] = None,
) -> List[Dict[str, Any]]:
    """按声明顺序解析收件人；保持 kind/ref 结构，user_ids 已去重。"""
    resolver = role_resolver or _default_role_resolver
    validate_actor = actor_validator or actor_directory.resolve_actor_optional
    seen: set = set()
    resolved: List[Dict[str, Any]] = []

    for item in recipients or []:
        entry = item if isinstance(item, Mapping) else {}
        kind = str(entry.get('kind') or '')
        ref = entry.get('ref')
        if kind == 'record_owner':
            candidates = [_record_user(record, 'owner_id', 'created_by')]
        elif kind == 'creator':
            candidates = [_record_user(record, 'created_by')]
        elif kind == 'user':
            candidates = [as_int(ref)]
        elif kind == 'role':
            candidates = list(resolver(ref, data_source) or [])
        elif kind == 'followers':
            candidates = _record_followers(record)
        else:
            candidates = []

        user_ids: List[int] = []
        for candidate in candidates:
            if candidate is None or candidate in seen:
                continue
            if validate_actor(candidate, data_source) is None:
                continue
            seen.add(candidate)
            user_ids.append(candidate)
        resolved.append({'kind': kind, 'ref': ref, 'user_ids': user_ids})
    return resolved


def _supported_channels() -> Iterable[str]:
    return DELIVERY_CHANNELS


def resolve_channels(rule: Any, template: Optional[Mapping[str, Any]] = None,
                     supported: Optional[Iterable[str]] = None) -> List[str]:
    declared = [str(channel) for channel in (getattr(rule, 'channels', None) or [])]
    if not declared and isinstance(template, Mapping):
        declared = [str(channel) for channel in (template.get('channels') or [])]
    if not declared:
        declared = [DEFAULT_CHANNEL]
    allowed = list(supported if supported is not None else _supported_channels())
    return [channel for channel in declared if channel in allowed]


def build_dedupe_key(event_id: Any, channel: str, recipient_key: str,
                     template: str, mode: str = 'per_recipient') -> str:
    prefix = '%s:%s' % (event_id or '', channel)
    if mode == 'per_event':
        return '%s:%s' % (prefix, template or '')
    return '%s:%s:%s' % (prefix, recipient_key, template or '')


@dataclass
class NotificationDecision:
    matched: bool = False
    send: bool = False
    rule_key: str = ''
    channels: List[str] = field(default_factory=list)
    recipients: List[Dict[str, Any]] = field(default_factory=list)
    template: str = ''
    dedupe_key: str = ''
    dedupe_keys: List[str] = field(default_factory=list)
    suppress_reason: Optional[str] = None
    augment_subscribers: bool = False
    explain: List[Dict[str, Any]] = field(default_factory=list)
    routing: Dict[str, Any] = field(default_factory=dict)
    evaluations: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'matched': self.matched,
            'send': self.send,
            'rule_key': self.rule_key,
            'channels': list(self.channels),
            'recipients': [dict(item) for item in self.recipients],
            'template': self.template,
            'dedupe_key': self.dedupe_key,
            'dedupe_keys': list(self.dedupe_keys),
            'suppress_reason': self.suppress_reason,
            'augment_subscribers': self.augment_subscribers,
            'explain': [dict(item) for item in self.explain],
            'routing': dict(self.routing),
            'evaluations': [dict(item) for item in self.evaluations],
        }


def _decision(matched: bool, send: bool, suppress_reason: Optional[str],
              evaluations: List[Dict[str, Any]], explain: List[Dict[str, Any]],
              **kwargs: Any) -> NotificationDecision:
    decision = NotificationDecision(
        matched=matched, send=send, suppress_reason=suppress_reason,
        evaluations=evaluations, explain=explain, **kwargs)
    decision.routing = {
        'channels': list(decision.channels),
        'recipients': [dict(item) for item in decision.recipients],
        'template': decision.template,
        'dedupe_key': decision.dedupe_key,
        'dedupe_keys': list(decision.dedupe_keys),
    }
    return decision


def evaluate(
        event: Mapping[str, Any],
        object_type: Optional[str] = None,
        data_source=None,
        *,
        today: Optional[str] = None,
        actor_validator: Optional[Callable[[Any, Any], Any]] = None,
        role_resolver: Optional[Callable[[Any, Any], List[int]]] = None,
        template_lookup: Optional[Callable[[str], Optional[Mapping[str, Any]]]] = None,
        supported_channels: Optional[Iterable[str]] = None,
) -> NotificationDecision:
    """对单个事件求值通知路由规则（纯读，不产生副作用）。"""
    event = event or {}
    object_type = str(object_type or event.get('object_type') or event.get('entity') or '')
    event_name = _event_name_of(event)
    event_names = _event_names_of(event)
    event_id = event.get('id') if event.get('id') is not None else event.get('event_id')
    today = today or date.today().isoformat()
    record = _condition_record(event)

    evaluations: List[Dict[str, Any]] = []
    matched_rule = None
    matched_explain: List[Dict[str, Any]] = []

    for rule in _sorted_rules(iter_notification_rules(object_type)):
        rule_key = str(getattr(rule, 'id', '') or '')
        rule_event = str(getattr(rule, 'event_name', '') or '')
        base = {
            'rule_key': rule_key,
            'event_name': rule_event,
            'priority': _rule_priority(rule),
            'explain': [],
        }
        if (rule_event.lower() not in event_names
                and normalize_event_type(rule_event) not in event_names):
            base['status'] = 'event_mismatch'
            evaluations.append(base)
            continue
        if not bool(getattr(rule, 'enabled', True)):
            base['status'] = 'disabled'
            evaluations.append(base)
            continue
        if not _in_effect(rule, today):
            base['status'] = 'not_effective'
            evaluations.append(base)
            continue
        try:
            conditions = validate_condition_text(getattr(rule, 'condition', '') or '')
        except ConditionParseError as exc:
            base['status'] = 'invalid_condition'
            base['reason'] = str(exc)
            evaluations.append(base)
            continue
        result = rule_predicate.evaluate(record, _to_predicate_nodes(conditions))
        base['explain'] = result.explain
        base['status'] = 'hit' if result.passed else 'not_matched'
        evaluations.append(base)
        if result.passed and matched_rule is None:
            matched_rule = rule
            matched_explain = result.explain

    if matched_rule is None:
        # 有同事件规则但全部被禁用/未生效时，给出更精确的抑制原因。
        reason = 'no_rule_matched'
        if any(item.get('status') == 'disabled' for item in evaluations):
            reason = 'rule_disabled'
        return _decision(False, False, reason, evaluations, [])

    rule_key = str(getattr(matched_rule, 'id', '') or '')
    template_name = str(getattr(matched_rule, 'notification_template', '') or '')
    template_meta: Optional[Mapping[str, Any]] = None
    if template_lookup is not None:
        try:
            template_meta = template_lookup(template_name or event_name) or None
        except Exception as exc:
            logger.warning('[notification] 模板 %r 查询失败：%s', template_name, exc)
    template = template_name or str((template_meta or {}).get('event_name') or event_name)

    channels = resolve_channels(matched_rule, template_meta, supported_channels)
    recipients = resolve_recipients(
        getattr(matched_rule, 'recipients', None) or [], record,
        data_source=data_source, role_resolver=role_resolver,
        actor_validator=actor_validator)

    if not channels:
        return _decision(True, False, 'channel_unsupported', evaluations,
                         matched_explain, rule_key=rule_key,
                         channels=[], recipients=recipients, template=template,
                         augment_subscribers=bool(
                             getattr(matched_rule, 'augment_subscribers', False)))

    user_ids: List[int] = []
    for entry in recipients:
        for user_id in entry.get('user_ids') or []:
            if user_id not in user_ids:
                user_ids.append(user_id)
    if not user_ids:
        return _decision(True, False, 'recipient_unresolved', evaluations,
                         matched_explain, rule_key=rule_key,
                         channels=channels, recipients=recipients, template=template,
                         augment_subscribers=bool(
                             getattr(matched_rule, 'augment_subscribers', False)))

    mode = str(getattr(matched_rule, 'dedupe', '') or 'per_recipient').lower()
    if mode not in DEDUPE_MODES:
        mode = 'per_recipient'
    dedupe_keys: List[str] = []
    for channel in channels:
        for user_id in user_ids:
            dedupe_keys.append(build_dedupe_key(
                event_id, channel, 'user:%s' % user_id, template, mode))

    return _decision(
        True, True, None, evaluations, matched_explain,
        rule_key=rule_key, channels=channels, recipients=recipients,
        template=template, dedupe_key=dedupe_keys[0], dedupe_keys=dedupe_keys,
        augment_subscribers=bool(getattr(matched_rule, 'augment_subscribers', False)))
