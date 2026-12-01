# -*- coding: utf-8 -*-
"""出站事件单管道（CAP-38 骨架，影子期）。

定位：
    出站投递的语义真源将收口到本模块；当前处于影子期，只提供纯函数与常量，
    不落库、不双写、不改变 ``change_event_dispatcher`` 的对外行为。

组成：
    retry_policy      退避/上限/超龄常量与判定（dispatcher 单向引用，禁止复制）
    build_plan        期望投递记录（影子产物可比记录，spec §18.12）
    diff_plan         「期望 vs notification_deliveries 实际行」逐条 diff
    enqueue/dispatch  接口占位：迁移评审通过前调用即抛 ``PipelineNotMigrated``

约束：
    - 复用 ``notification_deliveries`` 单表，不新增业务表；影子期所有写入仍由旧
      dispatcher 完成，本模块只读。
    - 纯函数、不读全局配置、不 fail-open；参数非法直接抛错，便于对等性测试。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from meta.core.notification_contract import normalize_channel

#: 自动重试退避：1m / 5m / 15m / 1h / 6h（重试策略唯一真源）
RETRY_BACKOFF_SECONDS = (60, 300, 900, 3600, 21600)
#: 自动重试上限；到达后终态 dead
MAX_DELIVERY_ATTEMPTS = 5
#: 可自动重试的 HTTP 状态：408 / 429；其余 4xx 视为永久错误
RETRYABLE_HTTP_STATUSES = frozenset({408, 429})
#: 投递自创建起的最长自动重试时限（小时）
RETRY_MAX_AGE_HOURS = 24
#: 面向人的渠道 ⇒ target_type='human'，其余（系统对接）⇒ 'system'
HUMAN_CHANNELS = ('in_app', 'email', 'sms', 'im')

#: 影子可比记录的来源类型（与 notification_deliveries.source_type 对齐）
SOURCE_TYPE_EVENT = 'event'

_PIPELINE_GATE_MSG = (
    'outbound_pipeline 尚未迁移：需先完成 spec §18.12 迁移评审，'
    '且影子 diff 连续 N 次为空后方可切流'
)


class PipelineNotMigrated(RuntimeError):
    """影子期门禁：迁移评审通过前禁止调用新管道写路径。"""


# ------------------------------------------------------------------ retry policy
def retry_delay_seconds(attempts: int) -> Optional[int]:
    """第 attempts 次失败后的退避秒数；None 表示不自动重试。"""
    if attempts < 1 or attempts >= MAX_DELIVERY_ATTEMPTS:
        return None
    return RETRY_BACKOFF_SECONDS[attempts - 1]


def is_retryable_http_status(status_code: Optional[int]) -> bool:
    """HTTP 状态是否值得自动重试：408 / 429 / 5xx；无状态码按可重试处理。"""
    if status_code is None:
        return True
    if status_code in RETRYABLE_HTTP_STATUSES:
        return True
    return status_code >= 500


def retry_expired(
    created_at: Any,
    now: Optional[datetime] = None,
    max_age_hours: int = RETRY_MAX_AGE_HOURS,
) -> bool:
    """投递自创建起是否已超过自动重试时限；无法解析创建时间按未超龄处理。"""
    created = _parse_time(created_at)
    if created is None:
        return False
    return (now or datetime.now()) - created >= timedelta(hours=max_age_hours)


def _parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(
            str(value).replace('Z', '+00:00')).replace(tzinfo=None)
    except ValueError:
        return None


# ------------------------------------------------------- 影子产物可比记录
def channel_of(target: Dict[str, Any]) -> str:
    """投递目标渠道归一（与 notification_deliveries 允许值同词表）。"""
    return normalize_channel((target or {}).get('channel'))


def recipient_key_for(
    target: Dict[str, Any], channel: Optional[str] = None
) -> Optional[str]:
    """投递幂等键：规则收件人 ``user:<id>`` / 订阅行 ``sub:<id>``。"""
    key = (target or {}).get('recipient_key')
    if key:
        return str(key)
    subscription_id = target.get('id')
    if subscription_id is not None:
        return 'sub:%s' % subscription_id
    user_id = target.get('user_id')
    if user_id is not None:
        return 'user:%s' % user_id
    return None


def target_type_for(channel: str) -> str:
    """渠道 → 目标类型：human / system。"""
    return 'human' if channel in HUMAN_CHANNELS else 'system'


def delivery_key(source_id: int, recipient_key: str, channel: str) -> str:
    """可比记录的稳定唯一键（与 UNIQUE(source_type, source_id, recipient_key, channel) 对应）。"""
    return 'event:%s|recipient:%s|channel:%s' % (
        source_id, recipient_key, channel)


def build_plan(
    event: Dict[str, Any],
    targets: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """重算「应有投递记录」（只读，不落库）。

    输入 ``targets`` 为订阅 / 规则收件人 / 集成路由的合并目标（与 dispatcher
    的派发目标同序），输出可直接与 ``notification_deliveries`` 逐条 diff。
    无事件 id 或无 recipient_key 的目标跳过（与旧路径一致：无法落库）。
    """
    event_id = int((event or {}).get('id') or 0)
    if not event_id:
        return []

    plan: List[Dict[str, Any]] = []
    for target in targets or []:
        channel = channel_of(target)
        recipient_key = recipient_key_for(target, channel)
        if recipient_key is None:
            continue
        subscription_id = target.get('id')
        plan.append({
            'key': delivery_key(event_id, recipient_key, channel),
            'source_type': SOURCE_TYPE_EVENT,
            'source_id': event_id,
            'event_id': event_id,
            'subscription_id': (int(subscription_id)
                                if subscription_id is not None else None),
            'recipient_key': recipient_key,
            'channel': channel,
            'rule_id': target.get('rule_id') or None,
            'target_type': target_type_for(channel),
        })
    return plan


#: 影子期参与等价比较的字段（状态类字段由旧路径独占，不比较）
_COMPARE_FIELDS = ('channel', 'subscription_id', 'rule_id', 'target_type')


def diff_plan(
    plan: Iterable[Dict[str, Any]],
    actual: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """逐条 diff 期望记录与实际投递行，返回差异列表（空列表 = 等价）。

    差异类型：
        plan_missing_delivery    期望有、实际无（漏建行）
        unexpected_delivery      实际有、期望无（多投 / 幽灵行）
        duplicate_delivery       同一稳定键出现多行（违反唯一语义）
        delivery_field_mismatch  同键的订阅/规则/渠道/目标类型不一致
    """
    diffs: List[Dict[str, Any]] = []

    expected: Dict[str, Dict[str, Any]] = {}
    for record in plan or []:
        key = record.get('key')
        if not key:
            continue
        if key in expected:
            diffs.append({'type': 'duplicate_plan_record', 'key': key})
            continue
        expected[key] = record

    seen: Dict[str, List[Dict[str, Any]]] = {}
    for row in actual or []:
        key = actual_delivery_key(row)
        if key is None:
            continue
        seen.setdefault(key, []).append(row)

    for key, rows in seen.items():
        if len(rows) > 1:
            diffs.append({
                'type': 'duplicate_delivery',
                'key': key,
                'count': len(rows),
            })
        record = expected.get(key)
        if record is None:
            diffs.append({
                'type': 'unexpected_delivery',
                'key': key,
                'delivery_id': rows[0].get('id'),
            })
            continue
        mismatched = _compare_fields(record, rows[0])
        if mismatched:
            diffs.append({
                'type': 'delivery_field_mismatch',
                'key': key,
                'fields': mismatched,
            })

    for key in expected:
        if key not in seen:
            diffs.append({'type': 'plan_missing_delivery', 'key': key})

    return diffs


def actual_delivery_key(row: Dict[str, Any]) -> Optional[str]:
    """实际投递行的稳定键；非事件来源或缺少幂等键时返回 None（不可比）。"""
    source_type = row.get('source_type')
    if source_type not in (None, '', SOURCE_TYPE_EVENT):
        return None
    if source_type == SOURCE_TYPE_EVENT:
        event_id = row.get('source_id')
    else:
        event_id = row.get('event_id')
    recipient_key = row.get('recipient_key')
    if not event_id or not recipient_key:
        return None
    channel = normalize_channel(row.get('channel'))
    return delivery_key(int(event_id), str(recipient_key), channel)


def _compare_fields(
    record: Dict[str, Any], row: Dict[str, Any]
) -> Dict[str, Any]:
    """比较可比字段；实际行缺失该列时不判定差异（旧库无迁移列）。"""
    mismatched: Dict[str, Any] = {}
    for field in _COMPARE_FIELDS:
        if field not in row:
            continue
        actual_value = row.get(field)
        if field == 'channel':
            actual_value = normalize_channel(actual_value)
        if actual_value != record.get(field):
            mismatched[field] = {
                'expected': record.get(field),
                'actual': actual_value,
            }
    return mismatched


# ------------------------------------------------------------------ 接口占位
def enqueue(ds, event: Dict[str, Any], targets: Iterable[Dict[str, Any]]):
    """写入期望投递记录（未迁移，影子期调用即拒绝）。"""
    raise PipelineNotMigrated(_PIPELINE_GATE_MSG)


def dispatch(ds, event_id: int, event: Dict[str, Any], targets=None):
    """推进投递状态机（未迁移，影子期调用即拒绝）。"""
    raise PipelineNotMigrated(_PIPELINE_GATE_MSG)