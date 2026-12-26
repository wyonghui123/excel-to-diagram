# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库用 v694 建表并造数，验证 v697 列删除/快照/回滚
# ALLOW_SQLITE_SYNTAX: 迁移测试直连 sqlite3 临时库验证 v697 DROP COLUMN/JSON 快照/回滚（已登记 db_backends SQLITE_ONLY_TESTS）
"""v697：告警回链列 legacy_task_id 归档 + 删除（正向 / 幂等 / 回滚 / verify）。"""
import json
import sqlite3
from pathlib import Path

from meta.migrations import v694__alert_event_metadata as v694
from meta.migrations import v696__task_kind_channel_alert_retire as v696
from meta.migrations import v697__retire_alert_event_legacy_task_id as v697

_LINKS = (
    ('t_legacy_a', 't_legacy_a', 1),
    ('t_legacy_b', 't_legacy_b', 1),
)


def _make_db(tmp_path, with_links=True):
    """v694 告警表 + tasks 基线表 + 告警行（默认 2 行带回链、1 行无回链）。"""
    db_path = tmp_path / 'v697.db'
    sqlite3.connect(str(db_path)).close()
    assert v694.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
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
    finally:
        conn.close()
    return db_path


def _q(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _cols(db_path):
    return [row[1] for row in
            _q(db_path, 'PRAGMA table_info(alert_events)')]


def test_migrate_archives_links_and_drops_column(tmp_path):
    db_path = _make_db(tmp_path)
    assert v697.migrate(db_path) is True
    assert v697.verify(db_path) is True

    assert 'legacy_task_id' not in _cols(db_path)
    keys = [row[0] for row in _q(
        db_path, 'SELECT alert_key FROM alert_events ORDER BY alert_key')]
    assert keys == ['k_a', 'k_b', 'k_c']

    archive = tmp_path / v697.ARCHIVE_FILENAME
    assert archive.exists()
    data = json.loads(archive.read_text(encoding='utf-8'))
    assert data['migration'] == v697.MIGRATION_NAME
    assert data['count'] == 2
    assert data['links'] == [
        {'alert_key': 'k_a', 'legacy_task_id': 't_legacy_a', 'tenant_id': 1},
        {'alert_key': 'k_b', 'legacy_task_id': 't_legacy_b', 'tenant_id': 1},
    ]


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v697.migrate(db_path) is True
    archive = tmp_path / v697.ARCHIVE_FILENAME
    first = archive.read_text(encoding='utf-8')
    assert v697.migrate(db_path) is True  # 第二次 [SKIP]
    assert archive.read_text(encoding='utf-8') == first
    assert 'legacy_task_id' not in _cols(db_path)
    assert v697.verify(db_path) is True


def test_migrate_without_links_skips_archive(tmp_path):
    db_path = _make_db(tmp_path, with_links=False)
    assert v697.migrate(db_path) is True
    assert v697.verify(db_path) is True
    assert not (tmp_path / v697.ARCHIVE_FILENAME).exists()
    assert 'legacy_task_id' not in _cols(db_path)
    assert len(_q(db_path, 'SELECT 1 FROM alert_events')) == 3


def test_rollback_restores_column_and_links(tmp_path):
    db_path = _make_db(tmp_path)
    assert v697.migrate(db_path) is True
    assert v697.rollback(db_path) is True
    assert 'legacy_task_id' in _cols(db_path)
    restored = _q(
        db_path,
        'SELECT alert_key, legacy_task_id FROM alert_events '
        'WHERE legacy_task_id IS NOT NULL ORDER BY alert_key')
    assert restored == [('k_a', 't_legacy_a'), ('k_b', 't_legacy_b')]
    assert v697.rollback(db_path) is True  # 幂等
    # 回滚后可重新迁移
    assert v697.migrate(db_path) is True
    assert v697.verify(db_path) is True
    assert 'legacy_task_id' not in _cols(db_path)


def test_migrate_conn_in_memory():
    conn = sqlite3.connect(':memory:')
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
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO tasks (id, task_kind) VALUES ('t_legacy_a', "
            "'atp_calibrate')")
        conn.commit()
    finally:
        conn.close()
    assert v697.verify(db_path) is False  # 列仍在 + tasks 仍有投影行
    assert v697.migrate(db_path) is True  # 删除列，但 tasks 投影行未清
    assert v697.verify(db_path) is False
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM tasks WHERE id = 't_legacy_a'")
        conn.commit()
    finally:
        conn.close()
    assert v697.verify(db_path) is True


def test_verify_detects_corrupt_archive(tmp_path):
    db_path = _make_db(tmp_path)
    assert v697.migrate(db_path) is True
    archive = tmp_path / v697.ARCHIVE_FILENAME
    archive.write_text('{bad json', encoding='utf-8')
    assert v697.verify(db_path) is False


def test_migrate_missing_db_returns_false(tmp_path):
    assert v697.migrate(tmp_path / 'nope.db') is False
    assert v697.verify(tmp_path / 'nope.db') is False


def test_retired_projection_kinds_match_v696():
    assert set(v697.RETIRED_PROJECTION_KINDS) == set(
        v696.RETIRED_TASK_KIND_VALUES)
    assert len(v697.RETIRED_PROJECTION_KINDS) == 24
