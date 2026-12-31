# -*- coding: utf-8 -*-
"""v694 平台统一告警元数据迁移三件套（migrate → 重复 migrate → verify → rollback）。"""
from pathlib import Path

import pytest
import yaml

from meta.migrations import v694__alert_event_metadata as v694
from meta.migrations._migration_schema import all_index_names, has_table, table_columns
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def test_v694_migrate_idempotent_verify_and_rollback(tmp_path):
    conn = new_compat_conn('alert_metadata.db', tmp_path=tmp_path)
    try:
        assert v694.migrate_conn(conn)
        assert v694.migrate_conn(conn) == {
            'tables': ['alert_events', 'alert_type_profiles'],
            'profiles_seeded': 0}
        conn.commit()
        assert v694.verify_conn(conn) is True

        assert has_table(conn, 'alert_events')
        assert has_table(conn, 'alert_type_profiles')

        # 24 行 profile 且无重复
        count = conn.execute(
            'SELECT COUNT(1) FROM alert_type_profiles '
            'WHERE tenant_id = 1').fetchone()[0]
        assert count == 24
        dup = conn.execute(
            'SELECT alert_type FROM alert_type_profiles GROUP BY alert_type '
            'HAVING COUNT(1) > 1').fetchall()
        assert not dup
        cols = set(table_columns(conn, 'alert_events'))
        assert {'alert_key', 'alert_type', 'severity', 'status', 'biz_type',
                'biz_id', 'source', 'title', 'payload', 'occurrences',
                'reopen_count', 'first_seen_at', 'last_seen_at',
                'acknowledged_by', 'acknowledged_at', 'resolved_by',
                'resolved_at', 'legacy_task_id', 'tenant_id'} <= cols
        indexes = set(all_index_names(conn))
        assert {'uq_alert_events_key', 'idx_alert_events_type_status',
                'idx_alert_events_biz', 'idx_alert_events_severity'} <= indexes

        assert v694.rollback_conn(conn) is True
        assert v694.rollback_conn(conn) is True  # 幂等
        conn.commit()
        assert not has_table(conn, 'alert_events')
        assert not has_table(conn, 'alert_type_profiles')
    finally:
        conn.close()


def test_v694_seed_values_match_spec(tmp_path):
    """种子 24 值与 alert_event.yaml inline enum 24 值完全一致（§15.2.1 L1370）。"""
    conn = new_compat_conn('alert_seed.db', tmp_path=tmp_path)
    try:
        assert v694.migrate_conn(conn)
        conn.commit()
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
    path = (Path(__file__).resolve().parents[2] / 'schemas'
            / 'alert_event.yaml')
    with open(path, 'r', encoding='utf-8') as fh:
        doc = yaml.safe_load(fh)
    return doc.get('fields') or []
