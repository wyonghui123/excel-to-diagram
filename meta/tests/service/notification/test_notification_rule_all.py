# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 投递表临时 DDL / PRAGMA / sqlite_master 经 new_compat_conn 翻译，双后端已验证。
# ALLOW_RAW_SQL: 测试内直接建临时投递/事件表并执行迁移 SQL 文件。
"""notification 规则合并测试（投递闭环 / 场景校验 / 接线优先级）。

合并自:
  - meta/tests/service/test_notification_rule_delivery.py
  - meta/tests/service/test_notification_rule_scenarios.py
  - meta/tests/service/test_notification_rule_wiring.py

覆盖:
  1. v283 迁移幂等；规则收件人（无订阅行）经 ``recipient_key='user:<id>'``
     落 notification_deliveries 并投递到 inbox，重复投递幂等、失败可重投；
  2. notification 场景注册 / 规则字段解析 / 加载期校验（M8-1 / R-A13）；
  3. 接线层 payload 兼容、去重与订阅三层优先级（M8-3 / R-A15 ~ R-A16）。
"""
import importlib.util
import os
import sys
from types import SimpleNamespace

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core import actor_directory
from meta.core import rule_scenarios
from meta.core.event_names import BO_STATUS_CHANGED
from meta.core.models import registry
from meta.core.notification_rule_evaluator import evaluate
from meta.core.rule_declaration_validator import validate_notification_rules
from meta.core.rule_dispatcher import _handle_notify
from meta.core.yaml_loader import parse_rule
from meta.services.change_event_dispatcher import ChangeEventDispatcher
from meta.services.notification_inbox_service import NotificationInboxService
from meta.services.notification_rule_service import NotificationRuleService
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    """测试自建投递/收件箱表无 tenant_id 列，走兼容模式「无列跳过」语义。"""
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

OBJECT_TYPE = 'demo_notify_dispatch'
_MIGRATION_SQL = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'add_notification_inbox_tables.sql'
)
_MIGRATION_V283 = os.path.join(
    _PROJECT_ROOT, 'meta', 'migrations', 'v283__notification_rule_delivery.py'
)

_CHANGE_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS change_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_type TEXT NOT NULL,
        object_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        changed_fields TEXT,
        old_values TEXT,
        new_values TEXT,
        payload TEXT,
        channels TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        status_reason TEXT,
        idempotency_key TEXT,
        retry_count INTEGER DEFAULT 0,
        created_at TEXT,
        delivered_at TEXT,
        audit_log_id INTEGER,
        retention_until TEXT
    )
"""

_CHANGE_SUBSCRIPTIONS_DDL = """
    CREATE TABLE IF NOT EXISTS change_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        object_type TEXT NOT NULL,
        event_types TEXT,
        channel TEXT DEFAULT 'in_app',
        filter_condition TEXT,
        webhook_url TEXT,
        webhook_secret TEXT,
        enabled INTEGER DEFAULT 1,
        created_at TEXT
    )
"""


def _execute_sql_file(adapter, path):
    with open(path, encoding='utf-8') as f:
        content = f.read()
    for statement in content.split(';'):
        lines = [ln for ln in statement.splitlines() if not ln.strip().startswith('--')]
        sql = '\n'.join(lines).strip()
        if sql:
            adapter.execute(sql)


def _run_v283(conn):
    spec = importlib.util.spec_from_file_location(
        'v283__notification_rule_delivery', _MIGRATION_V283)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.migrate_conn(conn) is True


def _make_ds(tmp_path):
    adapter = new_compat_conn('notify.db', tmp_path=tmp_path)
    adapter.execute(_CHANGE_EVENTS_DDL)
    adapter.execute(_CHANGE_SUBSCRIPTIONS_DDL)
    _execute_sql_file(adapter, _MIGRATION_SQL)
    adapter.commit()
    _run_v283(adapter)
    adapter.commit()
    return adapter


def _cleanup(ds):
    try:
        ds.close()
    except Exception:
        pass


def _rule():
    return parse_rule({
        'id': 'R-D1',
        'name': '大额确认通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': 'amount >= 1000',
        'channels': ['in_app'],
        'recipients': [{'kind': 'record_owner'}],
        'template': 'bo.status_changed',
        'dedupe': 'per_recipient',
        'priority': 10,
    })


def _event(event_id=301):
    return {
        'id': event_id,
        'object_type': OBJECT_TYPE,
        'object_id': 9,
        'event_type': 'state_changed',
        'changed_fields': ['status'],
        'old_values': {'status': 'draft'},
        'new_values': {'status': 'released', 'amount': 5000, 'created_by': 7},
        'payload': {'status': 'released'},
        'created_at': '2026-11-17T10:00:00',
        'retention_until': '2027-11-17T10:00:00',
    }


@pytest.fixture
def notify_rule(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(
        actor_directory, 'resolve_actor_optional',
        lambda user_id, data_source=None: {'id': int(user_id)},
    )
    registry.register(SimpleNamespace(id=OBJECT_TYPE, rules=[_rule()]))
    yield
    registry.unregister(OBJECT_TYPE)


def test_v283_is_idempotent(tmp_path):
    ds = _make_ds(tmp_path)
    try:
        _run_v283(ds)  # 重复执行不报错、不丢列
        ds.commit()
        columns = {row[1] for row in ds.execute(
            'PRAGMA table_info(notification_deliveries)')}
        indexes = {row[0] for row in ds.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        assert 'recipient_key' in columns
        assert 'rule_id' in columns
        assert 'uq_delivery_event_recipient_channel' in indexes
    finally:
        _cleanup(ds)


def test_rule_recipient_gets_delivery_and_inbox(notify_rule, tmp_path):
    ds = _make_ds(tmp_path)
    try:
        result = ChangeEventDispatcher(ds).dispatch(301, _event())
        assert result['matched'] == 1
        assert result['delivered'] == 1

        rows = ds.find('notification_deliveries', filters={'event_id': 301})
        assert len(rows) == 1
        delivery = rows[0]
        assert delivery['recipient_key'] == 'user:7'
        assert delivery['rule_id'] == 'R-D1'
        assert delivery['subscription_id'] is None
        assert delivery['channel'] == 'in_app'
        assert delivery['user_id'] == 7
        assert delivery['status'] == 'delivered'

        inbox, total = NotificationInboxService(ds).list(7)
        assert total == 1
        assert inbox[0]['delivery_id'] == delivery['id']
        assert inbox[0]['event_id'] == 301
    finally:
        _cleanup(ds)


def test_rule_recipient_delivery_is_idempotent(notify_rule, tmp_path):
    ds = _make_ds(tmp_path)
    try:
        dispatcher = ChangeEventDispatcher(ds)
        assert dispatcher.dispatch(301, _event())['delivered'] == 1
        again = dispatcher.dispatch(301, _event())
        assert again['delivered'] == 1

        rows = ds.find('notification_deliveries', filters={'event_id': 301})
        assert len(rows) == 1
        assert rows[0]['attempts'] == 1
        assert NotificationInboxService(ds).list(7)[1] == 1
    finally:
        _cleanup(ds)


def test_rule_recipient_redelivers_without_subscription(notify_rule, tmp_path):
    ds = _make_ds(tmp_path)
    try:
        dispatcher = ChangeEventDispatcher(ds)
        dispatcher.dispatch(301, _event())
        rows = ds.find('notification_deliveries', filters={'event_id': 301})
        # 未执行 v283 前失败的规则投递（failed）可凭 recipient_key 重投
        dispatcher._update_delivery(rows[0]['id'], {
            'status': 'failed', 'attempts': 1, 'next_retry_at': None,
        })
        assert dispatcher.prepare_retry(301) == 1
        stats = dispatcher.redeliver_pending(301, _event(), force=True)
        assert stats['attempted'] == 1
        assert stats['delivered'] == 1
    finally:
        _cleanup(ds)


# ----------------------------------------------------------------------
# 合并自 test_notification_rule_scenarios.py
# ----------------------------------------------------------------------
def _scenario_rule(**overrides):
    data = {
        'id': 'R-NOTIFY-1',
        'name': '状态变更通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': "status = 'confirmed'",
        'channels': ['in_app', 'email'],
        'recipients': [{'kind': 'record_owner'}],
        'template': 'bo.status_changed',
        'dedupe': 'per_recipient',
        'augment_subscribers': False,
        'priority': 100,
        'effective_from': '2026-01-01',
    }
    data.update(overrides)
    return parse_rule(data)


def _obj(rule):
    return SimpleNamespace(id='sales_order', rules=[rule])


def test_scenario_is_registered():
    spec = rule_scenarios.get_scenario('notification')
    assert spec is not None
    assert spec.handler == 'notification'
    assert spec.stage == 'notify'
    assert spec.trace_policy == 'all'
    assert spec.global_projection is False
    assert 'notification' in rule_scenarios.SOURCES
    assert rule_scenarios.SOURCE_CARRIERS['notification'] == 'bo_yaml'
    assert rule_scenarios.TRACE_SCENARIO_HANDLERS['notification'] == 'notification'
    assert 'notify' in rule_scenarios.TRACE_STAGES


def test_parse_reads_notification_fields():
    rule = _scenario_rule()
    assert rule.source_tags == ['notification']
    assert rule.event_name == BO_STATUS_CHANGED
    assert rule.channels == ['in_app', 'email']
    assert rule.recipients == [{'kind': 'record_owner'}]
    assert rule.notification_template == 'bo.status_changed'
    assert rule.dedupe == 'per_recipient'
    assert rule.augment_subscribers is False


def test_valid_rule_has_no_errors():
    assert validate_notification_rules([_obj(_scenario_rule())]) == []


def test_unknown_event_is_rejected():
    errors = validate_notification_rules(
        [_obj(_scenario_rule(event_name='x.not_registered'))])
    assert [error.code for error in errors] == [
        'RULE_NOTIFICATION_EVENT_UNKNOWN']


def test_invalid_channel_is_rejected():
    errors = validate_notification_rules([_obj(_scenario_rule(channels=['pigeon']))])
    assert 'RULE_NOTIFICATION_CHANNEL_INVALID' in [
        error.code for error in errors]


def test_invalid_recipient_kind_is_rejected():
    errors = validate_notification_rules(
        [_obj(_scenario_rule(recipients=[{'kind': 'everyone'}]))])
    assert 'RULE_NOTIFICATION_RECIPIENT_KIND_INVALID' in [
        error.code for error in errors]


def test_role_recipient_requires_ref():
    errors = validate_notification_rules(
        [_obj(_scenario_rule(recipients=[{'kind': 'role'}]))])
    assert 'RULE_NOTIFICATION_RECIPIENT_KIND_INVALID' in [
        error.code for error in errors]


def test_invalid_dedupe_is_rejected():
    errors = validate_notification_rules([_obj(_scenario_rule(dedupe='hourly'))])
    assert 'RULE_NOTIFICATION_DEDUPE_INVALID' in [
        error.code for error in errors]


def test_invalid_condition_is_rejected():
    errors = validate_notification_rules(
        [_obj(_scenario_rule(condition="a = 1 OR b = 2"))])
    assert 'RULE_CONDITION_INVALID' in [
        error.code for error in errors]


def test_unknown_operator_condition_uses_owner_error_code():
    errors = validate_notification_rules(
        [_obj(_scenario_rule(condition="a ~~ 1"))])
    assert 'RULE_OPERATOR_INVALID' in [
        error.code for error in errors]


def test_non_notification_rule_is_ignored():
    rule = parse_rule({
        'id': 'R-OTHER', 'name': '普通触发', 'type': 'trigger',
        'event_name': 'not-registered-at-all',
    })
    assert validate_notification_rules([_obj(rule)]) == []


# ----------------------------------------------------------------------
# 合并自 test_notification_rule_wiring.py
# ----------------------------------------------------------------------
OBJECT_TYPE_WIRING = 'demo_notify_order'


def _wiring_rule(**overrides):
    data = {
        'id': 'R-N1',
        'name': '大额确认通知',
        'type': 'trigger',
        'source_tags': ['notification'],
        'event_name': BO_STATUS_CHANGED,
        'condition': 'amount >= 1000',
        'channels': ['in_app'],
        'recipients': [{'kind': 'record_owner'}],
        'template': 'bo.status_changed',
        'dedupe': 'per_recipient',
        'priority': 10,
    }
    data.update(overrides)
    return parse_rule(data)


@pytest.fixture
def register():
    created = []

    def _register(*rules):
        registry.register(SimpleNamespace(id=OBJECT_TYPE_WIRING, rules=list(rules)))
        created.append(OBJECT_TYPE_WIRING)

    yield _register
    for object_type in created:
        registry.unregister(object_type)


def _wiring_event(**overrides):
    data = {
        'id': 99,
        'object_type': OBJECT_TYPE_WIRING,
        'event_type': 'state_changed',
        'new_values': {'amount': 5000, 'created_by': 7},
    }
    data.update(overrides)
    return data


def _sub(sub_id, channel, user_id):
    return {'id': sub_id, 'channel': channel, 'recipient_user_id': user_id}


def _service():
    return NotificationRuleService(
        actor_validator=lambda uid, ds=None: {'id': uid})


def test_notify_payload_keeps_old_keys_and_adds_new(register):
    register(_wiring_rule())
    service = _service()
    decision = service.evaluate(_wiring_event())
    payload = service.notify_payload(decision, _wiring_event())

    assert payload['rule_key'] == 'R-N1'
    assert payload['object_type'] == OBJECT_TYPE_WIRING
    assert payload['record_id'] == 99
    assert payload['message'] == ''
    assert payload['event_id'] == 99
    assert payload['channels'] == ['in_app']
    assert payload['dedupe_key'] == decision.dedupe_key
    assert payload['template'] == 'bo.status_changed'
    assert 'suppress_reason' not in payload


def test_handle_notify_preserves_legacy_payload():
    captured = {}
    ctx = {
        'rule_key': 'R-1',
        'object_type': 'demo',
        'record_id': 3,
        'message': 'hello',
        'notify': captured.update,
    }
    result = _handle_notify(None, ctx)
    assert result['action'] == 'notify'
    assert captured == {
        'rule_key': 'R-1',
        'object_type': 'demo',
        'record_id': 3,
        'message': 'hello',
    }


def test_handle_notify_appends_routing_keys():
    captured = {}
    ctx = {
        'rule_key': 'R-1',
        'object_type': 'demo',
        'record_id': 3,
        'message': 'hello',
        'notify': captured.update,
        'event_id': 3,
        'channels': ['in_app'],
        'recipients': [{'kind': 'user', 'user_ids': [7]}],
        'template': 'bo.status_changed',
        'dedupe_key': '3:in_app:user:7:bo.status_changed',
    }
    _handle_notify(None, ctx)
    assert captured['channels'] == ['in_app']
    assert captured['dedupe_key'] == '3:in_app:user:7:bo.status_changed'
    assert captured['recipients'] == [{'kind': 'user', 'user_ids': [7]}]


def test_rule_takes_over_by_default(register):
    register(_wiring_rule())
    service = _service()
    subscribers = [_sub(1, 'in_app', 7), _sub(2, 'email', 8)]
    plan = service.plan(_wiring_event(), subscribers)

    assert plan.rule_matched is True
    assert plan.send is True
    assert plan.subscriptions == []
    assert [item['channel'] for item in plan.duplicate_suppressed] == ['in_app']
    assert plan.duplicate_suppressed[0]['reason'] == 'duplicate_suppressed'


def test_augment_subscribers_keeps_non_overlapping(register):
    register(_wiring_rule(augment_subscribers=True))
    service = _service()
    subscribers = [_sub(1, 'in_app', 7), _sub(2, 'email', 8)]
    plan = service.plan(_wiring_event(), subscribers)

    assert [item['id'] for item in plan.subscriptions] == [2]
    assert [item['subscription_id'] for item in plan.duplicate_suppressed] == [1]


def test_unmatched_rule_keeps_subscribers(register):
    register(_wiring_rule())
    service = _service()
    subscribers = [_sub(1, 'in_app', 7)]
    plan = service.plan(_wiring_event(event_type='updated'), subscribers)

    assert plan.rule_matched is False
    assert plan.subscriptions == subscribers
    assert plan.suppress_reason is None


def test_unmatched_rule_without_subscribers_is_skipped(register):
    service = NotificationRuleService()
    plan = service.plan(_wiring_event(event_type='updated'), [])
    assert plan.rule_matched is False
    assert plan.subscriptions == []
    assert plan.suppress_reason == 'no_subscriber'


def test_suppressed_rule_clears_subscribers(register):
    register(_wiring_rule())
    service = _service()
    event = _wiring_event(new_values={'amount': 5000})
    plan = service.plan(event, [_sub(1, 'in_app', 7)])

    assert plan.rule_matched is True
    assert plan.send is False
    assert plan.subscriptions == []
    assert plan.suppress_reason == 'recipient_unresolved'


def test_dedupe_key_survives_service_evaluate(register):
    register(_wiring_rule())
    service = _service()
    first = service.evaluate(_wiring_event())
    second = service.evaluate(_wiring_event())
    direct = evaluate(_wiring_event(), actor_validator=lambda uid, ds=None: {'id': uid})
    assert first.dedupe_key == second.dedupe_key == direct.dedupe_key


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
