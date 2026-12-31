# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移用例在用例级隔离库手写 tasks / task_kind_profiles 基线表与造数
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（按 is_pg_shim 换 BIGSERIAL）
"""v695：旅程模板种子 + 存量渠道告警回填（正向 / 幂等 / verify / rollback）。"""
import json
from pathlib import Path

import pytest

from meta.migrations import v694__alert_event_metadata as v694
from meta.migrations import v695__journey_template_and_alert_backfill as v695
from meta.migrations._migration_schema import all_index_names, has_table
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

_CHANNEL_KINDS = v695.LEGACY_CHANNEL_ALERT_KINDS
_OTHER_KINDS = ('wms_pick', 'store_pick', 'service_review')

#: (id, task_kind, status, inputs, code, priority, origin_key, created_at)
_TASKS = (
    ('t_pending', 'channel_off_shelf', 'pending',
     '{"biz_type": "channel_listing", "biz_id": 101}', 'AL-001', 'P1',
     'ch:1', '2026-01-01 08:00:00'),
    ('t_done', 'channel_invoice_upload', 'done',
     '{"biz_type": "channel_order", "biz_id": 202}', 'AL-002', 'P2',
     'ch:2', '2026-01-02 08:00:00'),
    ('t_failed', 'channel_waybill_failed', 'failed',
     '{"biz_type": "channel_order", "biz_id": 303}', 'AL-003', 'P1',
     'ch:3', '2026-01-03 08:00:00'),
    ('t_blocked', 'channel_address_decrypt_failed', 'blocked',
     '{"biz_type": "channel_order", "biz_id": 404}', 'AL-004', 'P0',
     'ch:4', '2026-01-04 08:00:00'),
    ('t_other', 'wms_pick', 'pending', '{}', 'WO-001', 'P2', 'wo:1',
     '2026-01-05 08:00:00'),
)


def _make_conn(tmp_path):
    """v694 告警两表 + tasks / task_kind_profiles 基线表与造数。"""
    conn = new_compat_conn('v695.db', tmp_path=tmp_path)
    assert v694.migrate_conn(conn)
    autoinc = 'INTEGER PRIMARY KEY AUTOINCREMENT'
    if getattr(conn, 'is_pg_shim', False):
        autoinc = 'BIGSERIAL PRIMARY KEY'
    conn.execute(
        'CREATE TABLE tasks ('
        'id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), '
        'title VARCHAR(200) NOT NULL, description TEXT, status VARCHAR(200), '
        'priority VARCHAR(200), inputs TEXT, task_kind VARCHAR(40), '
        'origin_key VARCHAR(120), created_at DATETIME, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.execute(
        'CREATE TABLE task_kind_profiles ('
        'id %s, kind VARCHAR(40) NOT NULL, '
        'is_enabled INTEGER NOT NULL DEFAULT 1, '
        'tenant_id INTEGER NOT NULL DEFAULT 1, UNIQUE (tenant_id, kind))'
        % autoinc)
    for kind in _CHANNEL_KINDS + _OTHER_KINDS:
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, is_enabled, tenant_id) '
            'VALUES (?, 1, 1)', (kind,))
    for (task_id, kind, status, inputs, code, priority, origin_key,
         created_at) in _TASKS:
        conn.execute(
            'INSERT INTO tasks (id, code, title, description, status, '
            'priority, inputs, task_kind, origin_key, created_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)',
            (task_id, code, '告警 %s' % task_id, '摘要 %s' % task_id,
             status, priority, inputs, kind, origin_key, created_at))
    conn.commit()
    return conn


def _q(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _snapshot_tasks(conn):
    return _q(conn, 'SELECT * FROM tasks ORDER BY id')


def test_migrate_seeds_templates_and_backfills(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        tasks_before = _snapshot_tasks(conn)

        assert v695.migrate_conn(conn) == {
            'tables': ['journey_template_items'],
            'templates_seeded': 9, 'alert_events_backfilled': 4,
            'profiles_disabled': 24}
        conn.commit()
        assert v695.verify_conn(conn) is True

        # --- 部分 A：模板 9 项 ---
        counts = dict(_q(
            conn,
            'SELECT journey_type, COUNT(1) FROM journey_template_items '
            'GROUP BY journey_type'))
        assert counts == {'onboarding': 3, 'transfer': 3, 'offboarding': 3}
        blocking = {
            row[0] for row in _q(
                conn,
                "SELECT task_code FROM journey_template_items WHERE journey_type="
                "'offboarding' AND is_blocking = 1")}
        assert blocking == {'asset_return', 'access_revoke'}
        indexes = set(all_index_names(conn))
        assert {'uq_journey_template_item', 'idx_journey_template_type'} <= indexes

        # --- 部分 B：存量回填 4 行（t_other 不在 24 值内）---
        rows = _q(
            conn,
            "SELECT alert_key, alert_type, severity, status, biz_type, biz_id, "
            "source, title, summary, payload, occurrences, first_seen_at, "
            "last_seen_at, legacy_task_id, tenant_id FROM alert_events "
            "WHERE source = 'backfill' ORDER BY alert_key")
        assert [row[0] for row in rows] == [
            't_blocked', 't_done', 't_failed', 't_pending']
        by_key = {row[0]: row for row in rows}
        assert by_key['t_pending'][2:8] == (
            'minor', 'open', 'channel_listing', '101', 'backfill',
            '告警 t_pending')
        assert by_key['t_blocked'][1:4] == (
            'channel_address_decrypt_failed', 'critical', 'open')
        assert by_key['t_done'][3] == 'resolved'
        assert by_key['t_failed'][3] == 'ignored'
        assert by_key['t_pending'][8] == '摘要 t_pending'
        payload = json.loads(by_key['t_pending'][9])
        assert payload['legacy_status'] == 'pending'
        assert payload['legacy_priority'] == 'P1'
        assert payload['legacy_code'] == 'AL-001'
        assert payload['legacy_origin_key'] == 'ch:1'
        assert payload['legacy_inputs'] == {
            'biz_type': 'channel_listing', 'biz_id': 101}
        assert by_key['t_pending'][10] == 1
        assert by_key['t_pending'][11] == '2026-01-01 08:00:00'
        assert by_key['t_pending'][12] is not None
        assert by_key['t_pending'][13] == 't_pending'
        assert by_key['t_pending'][14] == 1

        # --- task_kind_profiles：24 渠道停用，其它保持启用 ---
        disabled = {row[0] for row in _q(
            conn, 'SELECT kind FROM task_kind_profiles WHERE is_enabled = 0')}
        assert disabled == set(_CHANNEL_KINDS)
        enabled_other = {row[0] for row in _q(
            conn, 'SELECT kind FROM task_kind_profiles WHERE is_enabled = 1')}
        assert enabled_other == set(_OTHER_KINDS)

        # --- tasks 不被修改 ---
        assert _snapshot_tasks(conn) == tasks_before
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v695.migrate_conn(conn) == {
            'tables': ['journey_template_items'],
            'templates_seeded': 9, 'alert_events_backfilled': 4,
            'profiles_disabled': 24}
        conn.commit()
        first = _q(
            conn,
            'SELECT alert_key, status, severity FROM alert_events ORDER BY alert_key')
        templates = _q(
            conn,
            'SELECT journey_type, task_code FROM journey_template_items '
            'ORDER BY id')
        assert v695.migrate_conn(conn) == {
            'tables': ['journey_template_items'],
            'templates_seeded': 0, 'alert_events_backfilled': 0,
            'profiles_disabled': 0}
        conn.commit()
        second = _q(
            conn,
            'SELECT alert_key, status, severity FROM alert_events ORDER BY alert_key')
        templates_again = _q(
            conn,
            'SELECT journey_type, task_code FROM journey_template_items '
            'ORDER BY id')
        assert second == first
        assert templates_again == templates
        assert len(second) == 4
        assert v695.verify_conn(conn) is True
    finally:
        conn.close()


def test_existing_alert_key_is_skipped(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        conn.execute(
            "INSERT INTO alert_events (alert_key, alert_type, severity, status, "
            "source, title, occurrences, tenant_id) VALUES "
            "('t_pending', 'channel_off_shelf', 'minor', 'open', 'service', "
            "'既有告警', 1, 1)")
        conn.commit()
        assert v695.migrate_conn(conn) == {
            'tables': ['journey_template_items'],
            'templates_seeded': 9, 'alert_events_backfilled': 3,
            'profiles_disabled': 24}
        conn.commit()
        rows = _q(
            conn,
            "SELECT source, occurrences FROM alert_events WHERE alert_key='t_pending'")
        assert rows == [('service', 1)]
        keys = {row[0] for row in _q(
            conn,
            "SELECT alert_key FROM alert_events WHERE source='backfill'")}
        assert keys == {'t_done', 't_failed', 't_blocked'}
    finally:
        conn.close()


def test_rollback_restores_profiles_and_drops_table(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v695.migrate_conn(conn) == {
            'tables': ['journey_template_items'],
            'templates_seeded': 9, 'alert_events_backfilled': 4,
            'profiles_disabled': 24}
        conn.commit()
        assert v695.rollback_conn(conn) is True
        conn.commit()
        assert v695.rollback_conn(conn) is True  # 幂等
        conn.commit()
        assert _q(
            conn,
            "SELECT COUNT(1) FROM alert_events WHERE source='backfill'")[0][0] == 0
        enabled = {row[0] for row in _q(
            conn,
            'SELECT kind FROM task_kind_profiles WHERE is_enabled = 1')}
        assert set(_CHANNEL_KINDS) | set(_OTHER_KINDS) == enabled
        assert not has_table(conn, 'journey_template_items')
        # 回滚后可重新迁移
        assert v695.migrate_conn(conn) == {
            'tables': ['journey_template_items'],
            'templates_seeded': 9, 'alert_events_backfilled': 4,
            'profiles_disabled': 24}
        conn.commit()
        assert v695.verify_conn(conn) is True
    finally:
        conn.close()


def test_seed_constants_match_single_truth():
    """迁移常量与 meta.core.journey_template / alert_event.yaml 单一真源一致。"""
    from meta.core import journey_template

    flat = tuple(
        (jtype, item['task_code'], item['assignee_role'], item['due_days'],
         1 if item['is_blocking'] else 0, item['sort_order'])
        for jtype, items in journey_template.TEMPLATE_SEEDS.items()
        for item in items)
    assert set(flat) == set(v695.JOURNEY_TEMPLATE_SEEDS)
    assert len(flat) == 9

    import yaml

    path = (Path(__file__).resolve().parents[2] / 'schemas'
            / 'alert_event.yaml')
    with open(path, 'r', encoding='utf-8') as fh:
        doc = yaml.safe_load(fh)
    field = next(item for item in doc['fields']
                 if item.get('id') == 'alert_type')
    enum_values = [item['value'] for item in field['enum_values']]
    assert set(enum_values) == set(v695.LEGACY_CHANNEL_ALERT_KINDS)
    assert len(enum_values) == 24
