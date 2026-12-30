# -*- coding: utf-8 -*-
"""AlertEventService 单测（PTOM S1；spec §15.4.1 + §16.3.1 report 三动作规则）。

fixture 精简库：v694.migrate_conn 建两表 + alert_type_profiles 24 种子 +
event_outbox / audit_logs 最小 DDL（hcm_p1_flow_fixture 同构）。
"""
import pytest

from meta.core.alert_type_profile import alert_type_label
from meta.services import alert_event_service as svc
from meta.services.alert_event_read_model import legacy_task_projection, worklist
from meta.tests.factories import alert_event_fixture as fixture
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture()
def ds():
    conn = new_compat_conn('alert_svc.db')
    fixture.create_alert_schema(conn)
    yield conn
    conn.close()


def _seed_profile(ds, alert_type='channel_order_exception', severity='major',
                  is_enabled=1, action_required=1):
    fixture.seed_alert_profile(
        ds, alert_type, severity=severity, is_enabled=is_enabled,
        action_required=action_required)


def _get(ds, alert_key):
    row = ds.execute(
        'SELECT * FROM alert_events WHERE alert_key = ?',
        [alert_key]).fetchone()
    return dict(row) if row else None


# ── report(trigger)：新建 ────────────────────────────────────────────────

def test_report_trigger_creates_open_event(ds):
    out = svc.report(ds, 'channel_order_exception', 'TK-001',
                     biz_type='sales_order', biz_id='SO-9',
                     title='超卖风险', summary='可用 0 需求 3')
    assert out['created'] is True
    assert out['status'] == 'open'
    assert out['occurrences'] == 1
    row = _get(ds, 'TK-001')
    assert row['alert_type'] == 'channel_order_exception'
    assert row['severity'] == 'major'  # profile 种子建议值兜底
    assert row['source'] == 'service'


def test_report_trigger_unknown_alert_type_rejected(ds):
    with pytest.raises(svc.AlertEventError) as exc_info:
        svc.report(ds, 'no_such_type', 'TK-X', title='x')
    assert exc_info.value.code == 'ALERT_TYPE_UNKNOWN'


def test_report_trigger_disabled_alert_type_rejected(ds):
    _seed_profile(ds, 'channel_waybill_failed', is_enabled=0)
    with pytest.raises(svc.AlertEventError) as exc_info:
        svc.report(ds, 'channel_waybill_failed', 'TK-D', title='x')
    assert exc_info.value.code == 'ALERT_TYPE_DISABLED'


# ── report(trigger)：聚合（幂等命中 open 只增 occurrences）────────────────

def test_report_trigger_aggregates_on_open(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='超卖风险')
    out = svc.report(ds, 'channel_order_exception', 'TK-001', title='超卖风险',
                     payload={'note': 'second'})
    assert out['created'] is False
    assert out['dropped'] is False
    assert out['occurrences'] == 2
    row = _get(ds, 'TK-001')
    assert row['status'] == 'open'
    assert 'second' in (row['payload'] or '')


def test_report_trigger_aggregate_keeps_last_seen_fresh(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    first = _get(ds, 'TK-001')['last_seen_at']
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    second = _get(ds, 'TK-001')['last_seen_at']
    assert second >= first


# ── report(trigger)：终态重开（§16.3.1 reopen 语义）───────────────────────

def test_report_trigger_reopens_terminal_event(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    svc.report(ds, 'channel_order_exception', 'TK-001', event_action='resolve')
    assert _get(ds, 'TK-001')['status'] == 'resolved'

    out = svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    assert out['reopened'] is True
    assert out['status'] == 'open'
    assert out['occurrences'] == 2
    assert out['reopen_count'] == 1
    row = _get(ds, 'TK-001')
    assert row['acknowledged_by'] is None
    assert row['resolved_by'] is None


def test_report_trigger_reopen_from_ignored_and_expired(ds):
    for key, action in (('TK-IG', 'ignore'), ('TK-EX', 'expire')):
        created = svc.report(ds, 'channel_order_exception', key, title='a')
        svc.transition(ds, created['alert_event_id'], action)
        out = svc.report(ds, 'channel_order_exception', key, title='a')
        assert out['reopened'] is True, key
        assert out['reopen_count'] == 1, key


def test_report_trigger_disabled_type_on_terminal_dropped(ds):
    """停用类型幂等命中终态行：dropped（不重开，§15.2.2 is_enabled 口径）。"""
    _seed_profile(ds, 'channel_waybill_failed')
    svc.report(ds, 'channel_waybill_failed', 'TK-D', title='a')
    svc.report(ds, 'channel_waybill_failed', 'TK-D', event_action='resolve')
    fixture.set_profile_enabled(ds, 'channel_waybill_failed', 0)
    out = svc.report(ds, 'channel_waybill_failed', 'TK-D', title='a')
    assert out['dropped'] is True
    assert out['dropped_reason'] == 'ALERT_TYPE_DISABLED'


# ── report(resolve / acknowledge)：三路语义 ──────────────────────────────

def test_report_resolve_transitions_to_resolved(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    out = svc.report(ds, 'channel_order_exception', 'TK-001', event_action='resolve',
                     actor='alice')
    assert out['status'] == 'resolved'
    row = _get(ds, 'TK-001')
    assert row['resolved_by'] == 'alice'
    assert row['resolved_at']


def test_report_resolve_without_open_alert_dropped(ds):
    out = svc.report(ds, 'channel_order_exception', 'TK-404', event_action='resolve')
    assert out['dropped'] is True
    assert out['dropped_reason'] == 'NO_OPEN_ALERT'


def test_report_resolve_on_terminal_dropped(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    svc.report(ds, 'channel_order_exception', 'TK-001', event_action='resolve')
    out = svc.report(ds, 'channel_order_exception', 'TK-001', event_action='resolve')
    assert out['dropped'] is True
    assert out['dropped_reason'] == 'ALREADY_TERMINAL'


def test_report_acknowledge_sets_snapshot(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    out = svc.report(ds, 'channel_order_exception', 'TK-001', event_action='acknowledge',
                     actor='bob')
    assert out['changed'] is True
    row = _get(ds, 'TK-001')
    assert row['status'] == 'acknowledged'
    assert row['acknowledged_by'] == 'bob'


def test_report_acknowledge_twice_noop(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    svc.report(ds, 'channel_order_exception', 'TK-001', event_action='acknowledge')
    out = svc.report(ds, 'channel_order_exception', 'TK-001',
                     event_action='acknowledge')
    assert out['changed'] is False
    assert out['status'] == 'acknowledged'


def test_report_acknowledge_no_open_alert_dropped(ds):
    out = svc.report(ds, 'channel_order_exception', 'TK-404',
                     event_action='acknowledge')
    assert out['dropped'] is True


# ── transition：人工流转入口 + 状态机声明边 ──────────────────────────────

def test_transition_alias_map_and_terminal_guard(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    out = svc.transition(ds, _get(ds, 'TK-001')['id'], 'ignore', actor='op1')
    assert out['status'] == 'ignored'
    with pytest.raises(svc.AlertEventError) as exc_info:
        svc.transition(ds, _get(ds, 'TK-001')['id'], 'resolve')
    assert exc_info.value.code == 'INVALID_TRANSITION'
    # reopen 放行
    out2 = svc.transition(ds, _get(ds, 'TK-001')['id'], 'reopen')
    assert out2['status'] == 'open'


def test_transition_unknown_action_rejected(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    with pytest.raises(svc.AlertEventError) as exc_info:
        svc.transition(ds, _get(ds, 'TK-001')['id'], 'explode')
    assert exc_info.value.code == 'INVALID_TRANSITION'


def test_transition_not_found(ds):
    with pytest.raises(svc.AlertEventError) as exc_info:
        svc.transition(ds, 99999, 'resolve')
    assert exc_info.value.code == 'ALERT_EVENT_NOT_FOUND'


# ── 事件 outbox：五事件落 outbox ─────────────────────────────────────────

def test_outbox_events_emitted(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')  # aggregated
    svc.report(ds, 'channel_order_exception', 'TK-001',
               event_action='acknowledge')  # acknowledged
    svc.report(ds, 'channel_order_exception', 'TK-001',
               event_action='resolve')  # resolved
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')  # reopened
    names = [row[0] for row in ds.execute(
        'SELECT event_name FROM event_outbox ORDER BY id')]
    assert names == ['alert.triggered', 'alert.aggregated',
                     'alert.acknowledged', 'alert.resolved',
                     'alert.reopened']


# ── 读模型白名单 ─────────────────────────────────────────────────────────

def test_worklist_whitelist_filter_rejected(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    out = worklist(ds, {'alert_type': 'channel_order_exception'})
    assert out['total'] == 1
    assert out['items'][0]['label'] == alert_type_label(
        'channel_order_exception')
    with pytest.raises(svc.AlertEventError) as exc_info:
        worklist(ds, {'password': 'x'})
    assert exc_info.value.code == 'INVALID_FILTER'
    with pytest.raises(svc.AlertEventError):
        worklist(ds, {}, order_by='password')


def test_worklist_join_profile_fields(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    out = worklist(ds, {'status': 'open'})
    item = out['items'][0]
    assert item['assignee_role'] == 'channel_ops'
    assert item['action_required'] == 1
    assert item['severity'] == 'major'


# ── S4：标签元数据派生 / reopen_count 暴露 / IN 过滤 / payload 附带 ────────

def test_worklist_label_derived_from_enum_metadata(ds):
    """label 来自 alert_event.yaml 枚举元数据，不是 alert_type 原码。"""
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    svc.report(ds, 'after_sale_deadline', 'TK-002', title='b')
    labels = {item['alert_type']: item['label']
              for item in worklist(ds)['items']}
    assert labels['channel_order_exception'] == '渠道订单异常'
    assert labels['after_sale_deadline'] == '售后时限（全渠道）'
    assert labels['channel_order_exception'] == alert_type_label(
        'channel_order_exception')
    # 未知编码回退原码（不抛错、不硬编码中文）
    assert alert_type_label('unknown_alert_x') == 'unknown_alert_x'
    assert alert_type_label(None) == ''


def test_worklist_exposes_reopen_count(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    svc.report(ds, 'channel_order_exception', 'TK-001', event_action='resolve')
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a')
    item = worklist(ds, {'alert_key': 'TK-001'})['items'][0]
    assert item['reopen_count'] == 1
    assert item['status'] == 'open'


def test_worklist_filter_list_in_semantics_and_payload(ds):
    svc.report(ds, 'channel_order_exception', 'TK-001', title='a',
               payload={'shop_id': 11, 'reason_code': 'R1'})
    svc.report(ds, 'channel_order_exception', 'TK-002', title='b')
    svc.report(ds, 'channel_order_exception', 'TK-002',
               event_action='resolve')
    out = worklist(ds, {'alert_key': ['TK-001', 'TK-002']})
    assert out['total'] == 2
    opened = worklist(ds, {'status': ['open', 'acknowledged']})
    assert [item['alert_key'] for item in opened['items']] == ['TK-001']
    with_payload = worklist(ds, {'alert_key': 'TK-001'},
                            include_payload=True)
    assert with_payload['items'][0]['payload']['shop_id'] == 11
    assert 'payload' not in worklist(ds, {'alert_key': 'TK-001'})['items'][0]


# ── 旧 tasks 只读投影兼容（S2 / §15.4.2）────────────────────────────────

def test_legacy_task_projection_reads_whitelisted_kind(ds):
    fixture.create_legacy_tasks_table(ds)
    fixture.seed_legacy_task(ds, 'T-legacy-1', 'channel_off_shelf', '旧告警')
    row = legacy_task_projection(ds, 'T-legacy-1')
    assert row is not None
    assert row['id'] == 'T-legacy-1'
    assert row['task_kind'] == 'channel_off_shelf'
    assert row['title'] == '旧告警'


def test_legacy_task_projection_rejects_non_whitelist_kind(ds):
    fixture.create_legacy_tasks_table(ds)
    fixture.seed_legacy_task(ds, 'T-other', 'wms_pick', '非告警任务')
    fixture.seed_legacy_task(ds, 'T-unknown-kind', 'channel_something_new')
    assert legacy_task_projection(ds, 'T-other') is None
    assert legacy_task_projection(ds, 'T-unknown-kind') is None
    assert legacy_task_projection(ds, 'T-not-exist') is None
    assert legacy_task_projection(ds, '') is None
