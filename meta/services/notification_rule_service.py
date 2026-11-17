# -*- coding: utf-8 -*-
"""通知规则路由服务（spec-rule-model §13.6 / M8-3）。

把 :mod:`meta.core.notification_rule_evaluator` 的决策接到变更事件派发链路：

    L1 规则命中            → 规则接管（默认不叠加订阅者）
    L2 规则未命中 / 显式叠加 → 保留 change_subscriptions 订阅
    L3 都未命中            → skipped / no_subscriber

本模块只做计划（plan），不写投递表；投递仍复用既有注入通道。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional

from meta.core.notification_rule_evaluator import (
    NotificationDecision, evaluate,
)

logger = logging.getLogger(__name__)


def _to_int(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@dataclass
class NotificationPlan:
    rule_matched: bool = False
    send: bool = False
    suppress_reason: Optional[str] = None
    augment_subscribers: bool = False
    subscriptions: List[Dict[str, Any]] = field(default_factory=list)
    duplicate_suppressed: List[Dict[str, Any]] = field(default_factory=list)
    decision: Optional[NotificationDecision] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'rule_matched': self.rule_matched,
            'send': self.send,
            'suppress_reason': self.suppress_reason,
            'augment_subscribers': self.augment_subscribers,
            'subscriptions': list(self.subscriptions),
            'duplicate_suppressed': list(self.duplicate_suppressed),
            'decision': self.decision.to_dict() if self.decision else None,
        }


def _subscription_user_id(subscription: Mapping[str, Any]) -> Optional[int]:
    for key in ('recipient_user_id', 'user_id'):
        user_id = _to_int(subscription.get(key))
        if user_id is not None:
            return user_id
    return None


class NotificationRuleService:
    """通知规则求值 + 与订阅者的优先级编排。"""

    def __init__(self, data_source=None, *, actor_validator=None,
                 role_resolver=None):
        self.ds = data_source
        # 仅供测试 / 特殊部署注入；生产走 actor 目录与角色词表的默认实现。
        self.actor_validator = actor_validator
        self.role_resolver = role_resolver

    # ------------------------------------------------------------ evaluate
    def _event_for_rules(self, event: Mapping[str, Any]) -> Dict[str, Any]:
        data = dict(event or {})
        if not data.get('event_name'):
            try:
                from meta.services.notification_template_service import (
                    notification_event_name,
                )
                event_name = notification_event_name(event)
            except Exception:  # noqa: BLE001 - 词表服务不可用时不阻断
                event_name = None
            if event_name:
                data['event_name'] = event_name
        return data

    def _template_lookup(self, name: str) -> Optional[Mapping[str, Any]]:
        from meta.services.notification_template_service import get_template
        if self.ds is None:
            return None
        return get_template(self.ds, name)

    def evaluate(self, event: Mapping[str, Any]) -> NotificationDecision:
        return evaluate(
            self._event_for_rules(event),
            object_type=event.get('object_type'),
            data_source=self.ds,
            template_lookup=self._template_lookup,
            actor_validator=self.actor_validator,
            role_resolver=self.role_resolver,
        )

    # ------------------------------------------------------------ plan
    def plan(self, event: Mapping[str, Any],
             subscriptions: Optional[Iterable[Mapping[str, Any]]] = None
             ) -> NotificationPlan:
        subscribers = [dict(item) for item in (subscriptions or [])]
        decision = self.evaluate(event)
        plan = NotificationPlan(
            rule_matched=decision.matched,
            send=decision.send,
            suppress_reason=decision.suppress_reason,
            augment_subscribers=decision.augment_subscribers,
            decision=decision,
        )

        if not decision.matched:
            # L2 / L3：规则未命中，订阅者照常；无人订阅则明确 skipped。
            plan.subscriptions = subscribers
            plan.suppress_reason = None if subscribers else 'no_subscriber'
            return plan

        rule_pairs = set()
        if decision.send:
            for channel in decision.channels:
                for entry in decision.recipients:
                    for user_id in entry.get('user_ids') or []:
                        rule_pairs.add((channel, int(user_id)))

        overlaps: List[Dict[str, Any]] = []
        kept: List[Dict[str, Any]] = []
        for subscription in subscribers:
            channel = str(subscription.get('channel') or '')
            user_id = _subscription_user_id(subscription)
            if decision.send and user_id is not None and (channel, user_id) in rule_pairs:
                overlaps.append({
                    'channel': channel,
                    'user_id': user_id,
                    'subscription_id': subscription.get('id'),
                    'reason': 'duplicate_suppressed',
                })
                continue
            kept.append(subscription)

        plan.duplicate_suppressed = overlaps
        if not decision.send:
            # 规则命中但被抑制（如收件人解析为空）：fail-closed，不再放行订阅。
            plan.subscriptions = []
        elif decision.augment_subscribers:
            plan.subscriptions = kept
        else:
            # 默认规则优先：规则接管投递，订阅不叠加（重叠项已记入 duplicate_suppressed）。
            plan.subscriptions = []
        return plan

    # ------------------------------------------------------------ payload
    @staticmethod
    def notify_payload(decision: NotificationDecision,
                       event: Mapping[str, Any]) -> Dict[str, Any]:
        """供 `_handle_notify` 注入通道使用的上下文（旧键 + 新键）。"""
        event = event or {}
        payload = {
            'rule_key': decision.rule_key,
            'object_type': str(event.get('object_type') or ''),
            'record_id': event.get('record_id', event.get('id')),
            'message': '',
        }
        extras = {
            'event_id': event.get('id', event.get('event_id')),
            'channels': decision.channels,
            'recipients': decision.recipients,
            'template': decision.template,
            'dedupe_key': decision.dedupe_key,
            'suppress_reason': decision.suppress_reason,
        }
        for key, value in extras.items():
            if value not in (None, '', [], {}):
                payload[key] = value
        return payload
