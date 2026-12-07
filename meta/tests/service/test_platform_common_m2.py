# -*- coding: utf-8 -*-
"""[M2 2026-11-16] 平台通用件契约测试（outbox 可靠性 / 通知模板 / 幂等 / 审计保留）

对应:
  docs/specs/spec-platform-common-capabilities-2026-11-16.md §6.5.7 ~ §6.5.10
  D-PC-04 / D-PC-07 / D-PC-11 / D-PC-12 / D-PC-14 / D-PC-16

说明:
  全部使用 sqlite3 内存库直接作为 data_source（生产函数只依赖 execute/fetchone），
  不依赖 create_app；退避时间通过注入 now 控制，不真实 sleep。
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from meta.core import idempotency
from meta.core.decision_effect import build_effect_key
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
    ensure_outbox_table,
    fetch_pending,
    mark_delivered,
    mark_failed,
    outbox_stats,
    replay_dead,
    replay_dead_range,
)
from meta.core.models import AuditConfig, MetaObject
from meta.core.yaml_loader import parse_audit_config
from meta.services import notification_template_service as templates

T0 = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# outbox 可靠性（M2-01 / D-PC-11 / D-PC-12）
# ─────────────────────────────────────────────────────────────────────────────

def _outbox_ds():
    conn = sqlite3.connect(':memory:')
    ensure_outbox_table(conn)
    return conn


def _contract(name='bo.status_changed'):
    return PublisherContract(app_id='demo', name=name, entity='order',
                             trigger='after_update')


def _enqueue(conn, entity_id=1, transaction_id='txn-1', dedupe_key=None):
    return enqueue_event(conn, _contract(), entity_id,
                         {'status': 'shipped'}, transaction_id,
                         dedupe_key=dedupe_key)


def test_outbox_backoff_dead_and_replay(monkeypatch):
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '1')
    conn = _outbox_ds()
    assert _enqueue(conn)
    assert len(fetch_pending(conn, now=T0)) == 1

    # 第 1 次失败 → 退避 2**1 = 2s
    assert mark_failed(conn, 1, 'boom', max_attempts=3, now=T0) == 'pending'
    assert fetch_pending(conn, now=T0) == []
    assert len(fetch_pending(conn, now=T0 + timedelta(seconds=3))) == 1
    assert outbox_stats(conn, now=T0 + timedelta(seconds=3))['pending'] == 1

    # 第 2 次失败 → 4s；第 3 次失败 → 死信
    mark_failed(conn, 1, 'boom', max_attempts=3, now=T0)
    assert mark_failed(conn, 1, 'boom', max_attempts=3, now=T0) == 'dead'
    assert fetch_pending(conn, now=T0 + timedelta(hours=1)) == []
    stats = outbox_stats(conn, now=T0)
    assert stats['dead'] == 1
    assert stats['pending'] == 0

    # 重放死信：回到 pending、attempts 归零；非 dead 行重放返回 False
    assert replay_dead(conn, 1) is True
    assert len(fetch_pending(conn, now=T0)) == 1
    assert replay_dead(conn, 1) is False


def test_outbox_replay_dead_range_by_dead_at(monkeypatch):
    """按 dead_at 时间区间重放：左闭右开，单边过滤与 limit 均生效。"""
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '0')
    conn = _outbox_ds()
    for entity_id in (1, 2, 3):
        _enqueue(conn, entity_id=entity_id, transaction_id='txn-%s' % entity_id)

    t1 = T0
    t2 = T0 + timedelta(hours=1)
    t3 = T0 + timedelta(hours=2)
    mark_failed(conn, 1, 'boom', max_attempts=1, now=t1)
    mark_failed(conn, 2, 'boom', max_attempts=1, now=t2)
    mark_failed(conn, 3, 'boom', max_attempts=1, now=t3)

    # [t1, t3) → 仅 1、2（右开区间不含 t3）
    assert replay_dead_range(conn, from_at=t1, to_at=t3) == [1, 2]
    # 已重放的不再命中；单边下界命中 3
    assert replay_dead_range(conn, from_at=t3) == [3]
    # 区间外 → 空列表
    assert replay_dead_range(conn, from_at=t3 + timedelta(hours=1)) == []


def test_outbox_replay_dead_range_limit_and_validation(monkeypatch):
    """limit 限制单批行数；缺少时间边界 / 非法时间 → ValueError。"""
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '0')
    conn = _outbox_ds()
    for entity_id in (1, 2):
        _enqueue(conn, entity_id=entity_id, transaction_id='txn-%s' % entity_id)
    mark_failed(conn, 1, 'boom', max_attempts=1, now=T0)
    mark_failed(conn, 2, 'boom', max_attempts=1,
                now=T0 + timedelta(minutes=1))

    assert replay_dead_range(conn, from_at=T0, to_at=T0 + timedelta(hours=1),
                             limit=1) == [1]
    assert replay_dead_range(conn, from_at=T0, to_at=T0 + timedelta(hours=1),
                             limit=1) == [2]

    with pytest.raises(ValueError):
        replay_dead_range(conn)
    with pytest.raises(ValueError):
        replay_dead_range(conn, from_at='not-a-date')


def test_outbox_backoff_disabled_retries_immediately(monkeypatch):
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '0')
    conn = _outbox_ds()
    _enqueue(conn)
    assert mark_failed(conn, 1, 'boom', max_attempts=3, now=T0) == 'pending'
    assert len(fetch_pending(conn, now=T0)) == 1


def test_outbox_dedupe_key_is_idempotent():
    conn = _outbox_ds()
    key = build_dedupe_key('bo.status_changed', 'order', 1, 'a->b')
    first = _enqueue(conn, dedupe_key=key)
    second = _enqueue(conn, transaction_id='txn-2', dedupe_key=key)
    assert first and second == first
    assert outbox_stats(conn)['pending'] == 1
    # 同一业务键在不同实体/状态指纹下不冲突
    assert build_dedupe_key('bo.status_changed', 'order', 2, 'a->b') != key


def test_outbox_stats_delivered_24h():
    conn = _outbox_ds()
    _enqueue(conn)
    mark_delivered(conn, 1, now=T0)
    stats = outbox_stats(conn, now=T0 + timedelta(hours=1))
    assert stats == {'pending': 0, 'oldest_age_seconds': 0, 'dead': 0,
                     'delivered_24h': 1}
    # 24h 窗口外的投递不计入
    later = outbox_stats(conn, now=T0 + timedelta(hours=30))
    assert later['delivered_24h'] == 0


# ─────────────────────────────────────────────────────────────────────────────
# 通知模板（M2-02 / D-PC-04）
# ─────────────────────────────────────────────────────────────────────────────

def _template_ds():
    conn = sqlite3.connect(':memory:')
    assert templates.ensure_notification_templates(conn) == 5
    assert templates.ensure_notification_templates(conn) == 0
    return conn


def test_notification_templates_seed_and_render():
    conn = _template_ds()
    template = templates.get_template(conn, 'approval.pending')
    assert template is not None
    assert template['channels'] == ('in_app', 'email')

    rendered = templates.render_template(template, {'title': '采购单 A'})
    assert '采购单 A' in rendered['subject']
    # 缺变量保留占位符，并收集到 missing
    assert '{doc_no}' in rendered['body']
    assert 'doc_no' in rendered['missing']
    assert 'applicant' in rendered['missing']
    assert templates.channel_supported(template, 'email') is True
    assert templates.channel_supported(template, 'webhook') is False


def test_notification_template_channel_skip():
    conn = _template_ds()
    result = templates.render_for_event(
        conn, 'export.generated',
        {'title': '导出任务 1', 'file_name': 'a.xlsx'}, channel='email')
    assert result is not None
    assert result['channel_supported'] is False
    assert '导出' in result['subject']

    disabled = templates.get_template(conn, 'not.exists')
    assert disabled is None


def test_notification_event_name_from_payload():
    event = {'payload': json.dumps({'notification_event': 'approval.pending'})}
    assert templates.notification_event_name(event) == 'approval.pending'
    assert templates.notification_event_name({'payload': {'title': 'x'}}) is None
    assert templates.notification_event_name({}) is None


# ─────────────────────────────────────────────────────────────────────────────
# 幂等键（M2-03 / D-PC-07 / D-PC-14）
# ─────────────────────────────────────────────────────────────────────────────

def test_build_key_formats():
    assert idempotency.build_key('import', 'JOB-1') == 'import:JOB-1:1'
    assert idempotency.build_key('export', 'JOB-2', 3) == 'export:JOB-2:3'
    # scope=None 保持 decision_effect 旧格式
    assert idempotency.build_key(None, 'T-1', 1, 1) == 'T-1:1'
    assert idempotency.build_key(None, 'T-1', 1, 2) == 'T-1:1:s2'
    assert idempotency.build_key('decision', 'T-1', 2, 3) == 'decision:T-1:2:s3'

    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.build_key('a:b', 'x')
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.build_key('import', '')
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.build_key('import', 'x', 0)


def test_decision_effect_key_delegates_without_format_change():
    assert build_effect_key('T-1', 1, 1) == 'T-1:1'
    assert build_effect_key('T-1', 1, 2) == 'T-1:1:s2'
    assert build_effect_key('T-1', 2, 1) == 'T-1:2'


def test_read_client_key_and_pii_guard():
    assert idempotency.read_client_key({'Idempotency-Key': ' abc-123 '}) == 'abc-123'
    assert idempotency.read_client_key({'idempotency-key': 'k-1'}) == 'k-1'
    assert idempotency.read_client_key({}) is None

    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.read_client_key({'Idempotency-Key': 'user@example.com'})
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.read_client_key({'Idempotency-Key': '13800138000'})
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.assert_key_sane('x' * (idempotency.MAX_KEY_LENGTH + 1))


def test_fingerprint_payload_is_order_insensitive():
    fp = idempotency.fingerprint_payload
    assert fp({'a': 1, 'b': 2}) == fp({'b': 2, 'a': 1})
    assert fp({'a': 1}) != fp({'a': 2})


# ─────────────────────────────────────────────────────────────────────────────
# 审计保留（M2-04 / D-PC-16）
# ─────────────────────────────────────────────────────────────────────────────

def test_audit_retention_defaults_and_yaml_override():
    meta = MetaObject(id='bo_demo', name='演示', table_name='bo_demo')
    assert isinstance(meta.audit, AuditConfig)
    # [P4-5b] 未声明 = None（继承 category 保留期），不再内置 18 个月默认
    assert meta.audit_retention_months is None

    meta.audit.retention_months = 24
    assert meta.audit_retention_months == 24

    meta.audit.retention_months = 0
    assert meta.audit_retention_months is None

    assert parse_audit_config({'retention_months': 6}).retention_months == 6
    assert parse_audit_config({}).retention_months is None
    assert parse_audit_config({'retention_months': 'bad'}).retention_months is None


# ─────────────────────────────────────────────────────────────────────────────
# 迁移 v230 幂等（outbox 列 / 模板表 / 投递回链）
# ─────────────────────────────────────────────────────────────────────────────

def test_migration_v230_is_idempotent(tmp_path):
    from meta.migrations.v230__platform_common_capabilities import migrate, verify

    db = tmp_path / 'demo.db'
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE event_outbox (id INTEGER PRIMARY KEY, '
                 'event_name TEXT NOT NULL, status TEXT NOT NULL DEFAULT '
                 "'pending', created_at TEXT NOT NULL DEFAULT '')")
    conn.execute('CREATE TABLE notification_deliveries (id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()

    assert migrate(db) is True
    assert migrate(db) is True  # 第二次全部走 SKIP 分支
    assert verify(db)['ok'] is True

    conn = sqlite3.connect(db)
    outbox_columns = {r[1] for r in conn.execute(
        'PRAGMA table_info(event_outbox)').fetchall()}
    delivery_columns = {r[1] for r in conn.execute(
        'PRAGMA table_info(notification_deliveries)').fetchall()}
    conn.close()
    assert {'dedupe_key', 'next_retry_at', 'dead_at'} <= outbox_columns
    assert 'template_id' in delivery_columns
