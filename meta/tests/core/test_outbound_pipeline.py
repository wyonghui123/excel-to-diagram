# -*- coding: utf-8 -*-
"""CAP-38 出站管道骨架（影子期）测试。

覆盖：
- 重试策略与旧 dispatcher 逐值对等，且常量单向引用（同一对象）
- 投递幂等键 / 渠道归一 / 目标类型派生与旧 dispatcher 一致
- 影子可比记录 ``build_plan`` 的字段与跳过规则
- ``diff_plan`` 四类差异 + 等价时为空
- 未迁移门禁：``enqueue`` / ``dispatch`` 显式拒绝
"""

from datetime import datetime, timedelta

import pytest

from meta.core import outbound_pipeline as pipeline
from meta.services import change_event_dispatcher as dispatcher
from meta.services.change_event_dispatcher import ChangeEventDispatcher

pytestmark = pytest.mark.unit


# ------------------------------------------------------------ 重试策略对等
def test_重试常量单向引用且为同一对象():
    assert dispatcher.MAX_DELIVERY_ATTEMPTS is pipeline.MAX_DELIVERY_ATTEMPTS
    assert dispatcher.RETRY_MAX_AGE_HOURS is pipeline.RETRY_MAX_AGE_HOURS
    assert pipeline.RETRY_BACKOFF_SECONDS == (60, 300, 900, 3600, 21600)
    assert pipeline.MAX_DELIVERY_ATTEMPTS == 5


@pytest.mark.parametrize('attempts', [0, 1, 2, 3, 4, 5, 6])
def test_退避秒数与旧派发器对等(attempts):
    assert (pipeline.retry_delay_seconds(attempts)
            == ChangeEventDispatcher.retry_delay_seconds(attempts))


@pytest.mark.parametrize('status_code', [None, 200, 400, 404, 408, 429, 500, 503])
def test_可重试状态判定与旧派发器对等(status_code):
    assert (pipeline.is_retryable_http_status(status_code)
            == ChangeEventDispatcher.is_retryable_status(status_code))


def test_超龄判定():
    now = datetime(2026, 12, 1, 12, 0, 0)
    assert pipeline.retry_expired(
        (now - timedelta(hours=25)).isoformat(), now) is True
    assert pipeline.retry_expired(
        (now - timedelta(hours=23)).isoformat(), now) is False
    assert pipeline.retry_expired(None, now) is False
    assert pipeline.retry_expired('not-a-time', now) is False


# ---------------------------------------------------- 幂等键 / 渠道 / 类型
def test_幂等键派生与旧派发器对等():
    cases = [
        {'id': 7, 'channel': 'in_app'},
        {'id': None, 'user_id': 9, 'channel': 'in_app'},
        {'recipient_key': 'rule:order.won', 'channel': 'webhook'},
        {},
    ]
    for target in cases:
        assert (pipeline.recipient_key_for(target, 'in_app')
                == ChangeEventDispatcher._recipient_key(target, 'in_app'))


def test_渠道归一与旧派发器对等():
    for raw in ('websocket', 'mail', 'webhook', 'feishu', None, ''):
        assert pipeline.channel_of({'channel': raw}) == ChangeEventDispatcher._channel({'channel': raw})


def test_目标类型派生():
    assert pipeline.target_type_for('in_app') == 'human'
    assert pipeline.target_type_for('im') == 'human'
    assert pipeline.target_type_for('webhook') == 'system'


# ------------------------------------------------------ 影子可比记录 plan
def _event(event_id=100):
    return {'id': event_id, 'object_type': 'sales_order', 'event_type': 'updated'}


def test_构建期望投递计划():
    targets = [
        {'id': 11, 'channel': 'in_app'},
        {'id': None, 'rule_id': 'rule:won', 'channel': 'webhook',
         'recipient_key': 'rule:won'},
        {'id': None, 'user_id': 3, 'channel': 'webhook',
         'connection_id': 8},
        {'id': None, 'channel': 'email'},  # 无 recipient_key → 跳过
    ]

    plan = pipeline.build_plan(_event(100), targets)

    assert [item['key'] for item in plan] == [
        'event:100|recipient:sub:11|channel:in_app',
        'event:100|recipient:rule:won|channel:webhook',
        'event:100|recipient:user:3|channel:webhook',
    ]
    assert plan[0]['subscription_id'] == 11
    assert plan[0]['target_type'] == 'human'
    assert plan[1]['rule_id'] == 'rule:won'
    assert plan[1]['target_type'] == 'system'
    assert plan[2]['subscription_id'] is None
    assert plan[2]['recipient_key'] == 'user:3'


def test_无事件id时计划为空():
    assert pipeline.build_plan({'id': None}, [{'id': 1, 'channel': 'in_app'}]) == []


# ---------------------------------------------------------------- diff_plan
def _record(key, **extra):
    base = {
        'key': key,
        'source_type': 'event',
        'source_id': 100,
        'event_id': 100,
        'subscription_id': 1,
        'recipient_key': 'sub:1',
        'channel': 'in_app',
        'rule_id': None,
        'target_type': 'human',
    }
    base.update(extra)
    return base


def _actual(**extra):
    row = {
        'id': 500,
        'source_type': 'event',
        'source_id': 100,
        'event_id': 100,
        'subscription_id': 1,
        'recipient_key': 'sub:1',
        'channel': 'in_app',
        'rule_id': None,
        'target_type': 'human',
        'status': 'delivered',
        'attempts': 1,
    }
    row.update(extra)
    return row


_KEY = 'event:100|recipient:sub:1|channel:in_app'


def test_期望与实际一致时无差异():
    assert pipeline.diff_plan([_record(_KEY)], [_actual()]) == []


def test_期望有实际无_漏建行():
    diffs = pipeline.diff_plan([_record(_KEY)], [])
    assert diffs == [{'type': 'plan_missing_delivery', 'key': _KEY}]


def test_实际有期望无_多投():
    diffs = pipeline.diff_plan([], [_actual()])
    assert diffs[0]['type'] == 'unexpected_delivery'
    assert diffs[0]['delivery_id'] == 500


def test_同键多行_重复投递():
    diffs = pipeline.diff_plan([_record(_KEY)], [_actual(), _actual(id=501)])
    types = [item['type'] for item in diffs]
    assert 'duplicate_delivery' in types
    assert diffs[0]['count'] == 2


def test_字段不一致():
    diffs = pipeline.diff_plan(
        [_record(_KEY)], [_actual(subscription_id=99, target_type='system')])
    assert diffs[0]['type'] == 'delivery_field_mismatch'
    assert set(diffs[0]['fields']) == {'subscription_id', 'target_type'}


def test_状态类字段不参与比较():
    diffs = pipeline.diff_plan(
        [_record(_KEY)],
        [_actual(status='dead', attempts=5, last_error='boom')])
    assert diffs == []


def test_消息来源行不参与事件对账():
    message_row = _actual(source_type='message', source_id=77, event_id=None)
    assert pipeline.diff_plan([], [message_row]) == []


# ---------------------------------------------------------------- 迁移门禁
def test_未迁移时_enqueue_与_dispatch_显式拒绝():
    with pytest.raises(pipeline.PipelineNotMigrated):
        pipeline.enqueue(None, _event(), targets=[])
    with pytest.raises(pipeline.PipelineNotMigrated):
        pipeline.dispatch(None, 100, _event())