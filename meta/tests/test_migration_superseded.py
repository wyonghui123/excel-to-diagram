# ALLOW_RAW_SQL: 用断言前置构造 history 失败记录与 superseded.txt
# -*- coding: utf-8 -*-
"""P1：superseded 名单 + v300 失败记录归档测试。"""

import sqlite3

import pytest

from meta.core.migration_runner import MigrationRunner, _load_superseded
from meta.migrations import v300__mark_superseded_migrations as v300
from meta.tests import inventory_test_doubles as inv

pytestmark = pytest.mark.unit


def test_load_superseded_ignores_comments_and_blanks(tmp_path):
    path = tmp_path / 'superseded.txt'
    path.write_text('# 说明\n\nfoo.py  # 理由\nbar.sql\n', encoding='utf-8')

    assert _load_superseded(str(tmp_path)) == {'foo.py', 'bar.sql'}


def test_load_superseded_missing_file_is_empty(tmp_path):
    assert _load_superseded(str(tmp_path)) == set()


def test_runner_loads_superseded_from_migrations_dir(tmp_path):
    (tmp_path / 'superseded.txt').write_text('legacy.py\n', encoding='utf-8')
    runner = MigrationRunner(object(), migrations_dir=str(tmp_path))

    assert 'legacy.py' in runner.superseded_migrations


def _history_db(tmp_path):
    path = tmp_path / 'history.db'
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE schema_migrations (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "migration_name TEXT UNIQUE, status TEXT, error_message TEXT)")
    for name in v300.SUPERSEDED:
        conn.execute(
            "INSERT INTO schema_migrations (migration_name, status, error_message) "
            "VALUES (?, 'FAILED', 'legacy failure')", [name])
    conn.execute(
        "INSERT INTO schema_migrations (migration_name, status) "
        "VALUES ('v301__future.py', 'SUCCESS')")
    conn.commit()
    conn.close()
    return path


def test_v300_marks_failed_as_superseded_idempotently(tmp_path):
    db = _history_db(tmp_path)

    assert v300.migrate(str(db)) is True
    assert v300.migrate(str(db)) is True
    assert v300.verify(str(db)) is True

    conn = sqlite3.connect(str(db))
    statuses = conn.execute(
        "SELECT status FROM schema_migrations WHERE migration_name IN (%s)"
        % ','.join('?' * len(v300.SUPERSEDED)), list(v300.SUPERSEDED)).fetchall()
    conn.close()
    assert {s[0] for s in statuses} == {'SUPERSEDED'}
