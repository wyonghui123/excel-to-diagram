# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写 tasks / alert_events 基线表并造数
"""v697：告警回链列 legacy_task_id 归档 + 删除（正向 / 幂等 / 回滚 / verify）。"""
import json

from meta.migrations import v694__alert_event_metadata as v694
from meta.migrations import v696__task_kind_channel_alert_retire as v696
from meta.migrations import v697__retire_alert_event_legacy_task_id as v697
from meta.migrations._migration_schema import table_columns
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path, with_links=True):
    """v694 告警表 + tasks 基线表 + 告警行（默认 2 行带回链、1 行无回链）。"""
    conn = new_compat_conn('v697.db', tmp_path=tmp_path)
    assert v694.migrate_conn(conn)
    conn.execute(
        'CREATE TABLE tasks (id VARCHAR(200) PRIMARY KEY, '
        'task_kind VARCHAR(40))')
    rows = [
        ('k_a', 'atp_calibrate', 'minor', 'open', 't_legacy_a'),
        ('k_b', 'offline_conflict', 'major', 'open', 't_legacy_b'),
        ('k_c', 'channel_off_shelf', 'minor', 'resolved', None),
    ]
    for alert_key, alert_type, severity, status, legacy in rows:
        if not with_links:
            legacy = None
        conn.execute(
            'INSERT INTO alert_events (alert_key, alert_type, severity, '
            'status, title, legacy_task_id, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, 1)',
            (alert_key, alert_type, severity, status,
             '告警 %s' % alert_key, legacy))
    conn.commit()
    return conn


def _cols(conn):
    return table_columns(conn, 'alert_events')


def test_migrate_archives_links_and_drops_column(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        db_path = tmp_path / 'v697.db'
        result = v697.migrate_conn(conn, db_path=db_path)
        conn.commit()
        assert result == {'skipped': False, 'links': 2}
        assert v697.verify_conn(conn) is True

        assert 'legacy_task_id' not in _cols(conn)
        keys = [row[0] for row in conn.execute(
            'SELECT alert_key FROM alert_events ORDER BY alert_key')]
        assert keys == ['k_a', 'k_b', 'k_c']

        archive = tmp_path / v697.ARCHIVE_FILENAME
        assert archive.exists()
        data = json.loads(archive.read_text(encoding='utf-8'))
        assert data['migration'] == v697.MIGRATION_NAME
        assert data['count'] == 2
        assert data['links'] == [
            {'alert_key': 'k_a', 'legacy_task_id': 't_legacy_a',
             'tenant_id': 1},
            {'alert_key': 'k_b', 'legacy_task_id': 't_legacy_b',
             'tenant_id': 1},
        ]
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        db_path = tmp_path / 'v697.db'
        assert v697.migrate_conn(conn, db_path=db_path) == {
            'skipped': False, 'links': 2}
        conn.commit()
        archive = tmp_path / v697.ARCHIVE_FILENAME
        first = archive.read_text(encoding='utf-8')
        assert v697.migrate_conn(conn, db_path=db_path) == {
            'skipped': True, 'links': 0}  # 第二次 [SKIP]
        assert archive.read_text(encoding='utf-8') == first
        assert 'legacy_task_id' not in _cols(conn)
        assert v697.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_without_links_skips_archive(tmp_path):
    conn = _make_conn(tmp_path, with_links=False)
    try:
        db_path = tmp_path / 'v697.db'
        result = v697.migrate_conn(conn, db_path=db_path)
        conn.commit()
        assert result == {'skipped': False, 'links': 0}
        assert v697.verify_conn(conn) is True
        assert not (tmp_path / v697.ARCHIVE_FILENAME).exists()
        assert 'legacy_task_id' not in _cols(conn)
        assert len(conn.execute('SELECT 1 FROM alert_events').fetchall()) == 3
    finally:
        conn.close()


def test_rollback_restores_column_and_links(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        db_path = tmp_path / 'v697.db'
        assert v697.migrate_conn(conn, db_path=db_path) == {
            'skipped': False, 'links': 2}
        assert v697.rollback_conn(conn, db_path=db_path) is True
        conn.commit()
        assert 'legacy_task_id' in _cols(conn)
        restored = conn.execute(
            'SELECT alert_key, legacy_task_id FROM alert_events '
            'WHERE legacy_task_id IS NOT NULL ORDER BY alert_key').fetchall()
        assert restored == [('k_a', 't_legacy_a'), ('k_b', 't_legacy_b')]
        assert v697.rollback_conn(conn, db_path=db_path) is True  # 幂等
        conn.commit()
        # 回滚后可重新迁移
        assert v697.migrate_conn(conn, db_path=db_path) == {
            'skipped': False, 'links': 2}
        conn.commit()
        assert v697.verify_conn(conn) is True
        assert 'legacy_task_id' not in _cols(conn)
    finally:
        conn.close()


def test_migrate_conn_minimal_schema(tmp_path):
    conn = new_compat_conn('v697_mem.db', tmp_path=tmp_path)
    try:
        conn.execute(
            'CREATE TABLE alert_events (alert_key VARCHAR(200), '
            'legacy_task_id VARCHAR(200), tenant_id INTEGER DEFAULT 1)')
        conn.execute(
            "INSERT INTO alert_events (alert_key, legacy_task_id) "
            "VALUES ('k1', 't1')")
        first = v697.migrate_conn(conn)
        assert first == {'skipped': False, 'links': 1}
        assert v697.verify_conn(conn) is True
        second = v697.migrate_conn(conn)
        assert second == {'skipped': True, 'links': 0}
    finally:
        conn.close()


def test_verify_fails_on_legacy_column_and_projection_rows(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        conn.execute(
            "INSERT INTO tasks (id, task_kind) VALUES ('t_legacy_a', "
            "'atp_calibrate')")
        conn.commit()
        assert v697.verify_conn(conn) is False  # 列仍在 + tasks 仍有投影行
        assert v697.migrate_conn(conn) == {'skipped': False, 'links': 2}
        conn.commit()
        assert v697.verify_conn(conn) is False  # 删列后 tasks 投影行未清
        conn.execute("DELETE FROM tasks WHERE id = 't_legacy_a'")
        conn.commit()
        assert v697.verify_conn(conn) is True
    finally:
        conn.close()


def test_verify_detects_corrupt_archive(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        db_path = tmp_path / 'v697.db'
        assert v697.migrate_conn(conn, db_path=db_path) == {
            'skipped': False, 'links': 2}
        conn.commit()
        archive = tmp_path / v697.ARCHIVE_FILENAME
        archive.write_text('{bad json', encoding='utf-8')
        assert v697._verify_archive(db_path) != []
    finally:
        conn.close()


def test_migrate_missing_db_returns_false(tmp_path):
    assert v697.migrate(tmp_path / 'nope.db') is False
    assert v697.verify(tmp_path / 'nope.db') is False


def test_retired_projection_kinds_match_v696():
    assert set(v697.RETIRED_PROJECTION_KINDS) == set(
        v696.RETIRED_TASK_KIND_VALUES)
    assert len(v697.RETIRED_PROJECTION_KINDS) == 24
