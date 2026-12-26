# -*- coding: utf-8 -*-
"""v694 平台统一告警元数据迁移三件套（migrate → 重复 migrate → verify → rollback）。"""
import sqlite3

import pytest

from meta.migrations import v694__alert_event_metadata as v694

pytestmark = pytest.mark.unit


def _tables(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()


def test_v694_migrate_idempotent_verify_and_rollback(tmp_path):
    db_path = tmp_path / 'alert_metadata.db'
    sqlite3.connect(str(db_path)).close()

    assert v694.migrate(db_path) is True
    assert v694.migrate(db_path) is True  # 幂等：种子判重 [SKIP]
    assert v694.verify(db_path) is True

    tables = _tables(db_path)
    assert {'alert_events', 'alert_type_profiles'} <= tables

    # 24 行 profile 且无重复
    conn = sqlite3.connect(str(db_path))
    try:
        count = conn.execute(
            'SELECT COUNT(1) FROM alert_type_profiles '
            'WHERE tenant_id = 1').fetchone()[0]
        assert count == 24
        dup = conn.execute(
            'SELECT alert_type FROM alert_type_profiles GROUP BY alert_type '
            'HAVING COUNT(1) > 1').fetchall()
        assert not dup
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(alert_events)').fetchall()}
        assert {'alert_key', 'alert_type', 'severity', 'status', 'biz_type',
                'biz_id', 'source', 'title', 'payload', 'occurrences',
                'reopen_count', 'first_seen_at', 'last_seen_at',
                'acknowledged_by', 'acknowledged_at', 'resolved_by',
                'resolved_at', 'legacy_task_id', 'tenant_id'} <= cols
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(alert_events)').fetchall()}
        assert {'uq_alert_events_key', 'idx_alert_events_type_status',
                'idx_alert_events_biz', 'idx_alert_events_severity'} <= indexes
    finally:
        conn.close()

    assert v694.rollback(db_path) is True
    assert v694.rollback(db_path) is True  # 幂等
    remaining = _tables(db_path)
    assert not ({'alert_events', 'alert_type_profiles'} & remaining)


def test_v694_seed_values_match_spec(tmp_path):
    """种子 24 值与 alert_event.yaml inline enum 24 值完全一致（§15.2.1 L1370）。"""
    db_path = tmp_path / 'alert_seed.db'
    sqlite3.connect(str(db_path)).close()
    assert v694.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        seeded = {row[0] for row in conn.execute(
            'SELECT alert_type FROM alert_type_profiles').fetchall()}
    finally:
        conn.close()
    enum_values = None
    for field in _alert_event_fields():
        if field.get('id') == 'alert_type':
            enum_values = {
                item['value'] for item in field.get('enum_values') or []}
    assert enum_values is not None, 'alert_event.yaml 缺 alert_type 枚举'
    assert seeded == enum_values
    assert len(seeded) == 24


def _alert_event_fields():
    import yaml

    path = 'meta/schemas/alert_event.yaml'
    with open(path, 'r', encoding='utf-8') as fh:
        doc = yaml.safe_load(fh)
    return doc.get('fields') or []
