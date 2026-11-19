# -*- coding: utf-8 -*-
"""通知路由规则契约常量（唯一事实源，spec-rule-model §13 / M8）。

本模块只放**声明期与展示期**共用的封闭枚举，不参与求值与投递：

- 规则来源标签 / 收件人类型 / 去重模式 / 抑制原因 / 默认渠道；
- 投递渠道闭集（``notification_deliveries.channel`` CHECK 允许值）；
- 规则词表事件闭集（``event_names.ALL_EVENTS`` 的展示快照）。

消费方：
    meta/core/notification_rule_evaluator.py   求值
    meta/core/rule_declaration_validator.py    加载期校验
    meta/services/change_event_dispatcher.py    投递
    meta/services/rule_catalog_service.py       规则中心通知页签 / view-config
"""
from __future__ import annotations

from meta.core.event_names import ALL_EVENTS

#: 规则来源逻辑标签：规则仍由 bo_yaml 承载，靠 source_tags 区分页签/筛选
NOTIFICATION_TAG = 'notification'

#: 收件人类型闭集（fail-closed：无法解析的收件人不回退管理员）
RECIPIENT_KINDS = frozenset(
    {'record_owner', 'creator', 'role', 'user', 'followers'})

#: 去重模式闭集
DEDUPE_MODES = frozenset({'per_event', 'per_recipient'})

#: 抑制原因闭集（指标 notification_suppressed_total 的 reason 标签）
SUPPRESS_REASONS = (
    'no_rule_matched', 'channel_unsupported', 'recipient_unresolved',
    'duplicate_suppressed', 'rule_disabled',
)

#: 规则未声明渠道时的默认渠道
DEFAULT_CHANNEL = 'in_app'

#: notification_deliveries.channel CHECK 允许值
DELIVERY_CHANNELS = ('in_app', 'webhook', 'im', 'email', 'sms')

#: change_subscriptions.channel 允许值（与投递渠道同词表，唯一事实源）
SUBSCRIPTION_CHANNELS = DELIVERY_CHANNELS

#: 历史/别名 → canonical channel
CHANNEL_ALIASES = {'websocket': 'in_app', 'mail': 'email'}


def normalize_channel(value, default: str = 'in_app') -> str:
    """把渠道词归一为 canonical 集合中的值；未知值回落 default。"""
    raw = str(value or '').strip().lower()
    if not raw:
        return default
    if 'webhook' in raw:
        return 'webhook'
    channel = CHANNEL_ALIASES.get(raw, raw)
    return channel if channel in DELIVERY_CHANNELS else default

#: 展示用中文名（规则中心通知页签 / 表单下拉）
RECIPIENT_KIND_LABELS = {
    'record_owner': '记录负责人',
    'creator': '创建人',
    'role': '角色',
    'user': '指定用户',
    'followers': '关注人',
}

DEDUPE_MODE_LABELS = {
    'per_event': '按事件去重',
    'per_recipient': '按收件人去重',
}

#: 规则词表事件名闭集（展示快照；求值仍直接读 ALL_EVENTS）
EVENT_OPTIONS = tuple(sorted(ALL_EVENTS))
