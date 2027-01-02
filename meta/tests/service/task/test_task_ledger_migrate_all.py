# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批225 双后端化：SQLite 专有夹具/用例已显式 PG skip，保留 SQLite 基线路径
"""旧执行账本退役 / 跨库投影 / 决策-生效对账 CLI（ledger_migrate / decision_reconcile）。

ALLOW_RAW_SQL：迁移与投影工具直连临时 SQLite 库，需 raw SQL escape hatch（conftest 按文件声明放行）。

覆盖:
  A. 账本统一 Phase 2（v165 冻结 / 跨库投影 / v166 退役）
     TC-LEDGER-001 v165：pending/running → cancelled，completed/failed 不动
     TC-LEDGER-002 v165：二次执行幂等（更新 0 行）
     TC-LEDGER-003 v165：rollback 把带标记的 cancelled 恢复为 pending
     TC-LEDGER-004 投影工具：task_executions + task_execution_archive → task_events
     TC-LEDGER-005 投影工具：二次执行 0 新增（幂等）
     TC-LEDGER-006 投影工具：--dry-run 不写库；--strict 未完成退出码 1
     TC-LEDGER-007 投影工具：库/表不可用退出码 2
     TC-LEDGER-008 v166：有行且未授权 → 拒绝删表
     TC-LEDGER-009 v166：授权后删表 + verify 通过
     TC-LEDGER-010 v166：表已不存在 → 幂等 True；rollback 重建空表
  B. 决策-生效跨库对账 CLI（B3 接线点②跨库分支）
     1. 库文件不存在 → 退出码 2（不静默新建空库）
     2. 干净库 → 退出码 0
     3. 存在 findings + --strict → 退出码 1
     4. 注入参数非法 JSON / 类型不符 → 退出码 2
"""
import json
import os
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.task_infra_schema import TASK_EXECUTION_DDL  # noqa: E402
from meta.migrations import v165__freeze_task_executions as v165  # noqa: E402
from meta.migrations import v166__retire_task_execution_ledger as v166  # noqa: E402
from meta.tools import task_execution_ledger_migrate as ledger  # noqa: E402
from meta.tools.task_decision_reconcile import main

ARCHIVE_TABLE = 'task_execution_archive'
ARCHIVE_DDL = TASK_EXECUTION_DDL.replace(
    'task_executions', ARCHIVE_TABLE).replace(
    'created_at DATETIME DEFAULT CURRENT_TIMESTAMP',
    'created_at DATETIME DEFAULT CURRENT_TIMESTAMP,\n'
    '        archived_at DATETIME DEFAULT CURRENT_TIMESTAMP',
)


# ─────────────────────────────────────────────────────────────────────────────
# 临时库构造
# ─────────────────────────────────────────────────────────────────────────────

def _insert(conn: sqlite3.Connection, table: str, row: dict) -> None:
    columns = ', '.join(row.keys())
    marks = ', '.join('?' for _ in row)
    conn.execute(
        'INSERT INTO "{0}" ({1}) VALUES ({2})'.format(table, columns, marks),
        tuple(row.values()),
    )


def _make_app_db(path: Path, executions=(), archive=()) -> Path:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(TASK_EXECUTION_DDL)
        conn.execute(ARCHIVE_DDL)
        for row in executions:
            _insert(conn, v165.TABLE, row)
        for row in archive:
            _insert(conn, ARCHIVE_TABLE, row)
        conn.commit()
    finally:
        conn.close()
    return path


def _prepare_platform_schema(source):
    """用真实 schema 建 task_events / task_worklogs（模板只建一次）。"""
    from meta.core.task_event_schema import ensure_task_event_tables

    ensure_task_event_tables(source)


def _prepare_task_schema(source):
    from meta.core.task_schema import ensure_task_tables

    ensure_task_tables(source)


@pytest.fixture(scope="module")
def _platform_db_template(tmp_path_factory):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件库验证 DDL/触发器语义，PG 无文件库等价物')
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "ledger_platform_tpl", _prepare_platform_schema)


@pytest.fixture(scope="module")
def _task_db_template(tmp_path_factory):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件库验证 DDL/触发器语义，PG 无文件库等价物')
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "ledger_task_tpl", _prepare_task_schema)


@pytest.fixture()
def platform_db(tmp_path, _platform_db_template):
    """独立平台库文件（复制模板，用例间完全隔离）。"""
    from meta.core.datasource import _clear_data_source_cache_for_testing
    from meta.tests.shared.db_schema import copy_sqlite_template

    dest = tmp_path / 'platform.db'
    copy_sqlite_template(_platform_db_template, dest)
    _clear_data_source_cache_for_testing()
    return dest


def _scalar(path: Path, sql: str, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


def _table_exists(path: Path, table: str) -> bool:
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _status_counts(path: Path) -> dict:
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            'SELECT status, COUNT(*) FROM "{0}" GROUP BY status'.format(v165.TABLE)
        ).fetchall()
        return {status: count for status, count in rows}
    finally:
        conn.close()


def _events(path: Path) -> list:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            'SELECT id, task_id, event_type, to_status, payload, occurred_at '
            'FROM task_events ORDER BY id'
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _exec_rows():
    return [
        {'id': 1, 'task_id': 101, 'status': 'pending',
         'queued_at': '2026-09-01 00:00:00'},
        {'id': 2, 'task_id': None, 'status': 'pending',
         'queued_at': '2026-09-01 00:00:00'},
        {'id': 3, 'task_id': 103, 'status': 'running',
         'queued_at': '2026-09-01 00:00:00', 'started_at': '2026-09-01 00:01:00'},
        {'id': 4, 'task_id': 104, 'status': 'completed',
         'completed_at': '2026-09-01 00:02:00'},
        {'id': 5, 'task_id': 105, 'status': 'failed',
         'completed_at': '2026-09-01 00:03:00'},
    ]


def _archive_rows():
    return [
        {'id': 1, 'task_id': 201, 'status': 'completed',
         'completed_at': '2026-08-01 00:00:00',
         'archived_at': '2026-09-01 00:00:00'},
        {'id': 2, 'task_id': None, 'status': 'failed',
         'completed_at': '2026-08-02 00:00:00',
         'archived_at': '2026-09-01 00:00:00'},
    ]


# ─────────────────────────────────────────────────────────────────────────────
# v165 冻结
# ─────────────────────────────────────────────────────────────────────────────

def test_v165_freezes_pending_and_running(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = _make_app_db(tmp_path / 'app.db', executions=_exec_rows())

    assert v165.migrate(db) is True
    assert v165.verify(db) is True

    assert _status_counts(db) == {'cancelled': 3, 'completed': 1, 'failed': 1}

    conn = sqlite3.connect(str(db))
    try:
        marked = conn.execute(
            'SELECT COUNT(*) FROM "{0}" WHERE status = ? AND '
            'completed_at IS NOT NULL AND error_message LIKE ?'.format(v165.TABLE),
            ('cancelled', '%' + v165.FROZEN_MARKER + '%'),
        ).fetchone()[0]
    finally:
        conn.close()
    assert marked == 3


def test_v165_is_idempotent(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = _make_app_db(tmp_path / 'app.db', executions=_exec_rows())

    assert v165.migrate(db) is True
    assert v165.migrate(db) is True  # 二次执行更新 0 行
    assert _status_counts(db) == {'cancelled': 3, 'completed': 1, 'failed': 1}


def test_v165_rollback_restores_pending(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = _make_app_db(tmp_path / 'app.db', executions=_exec_rows())
    assert v165.migrate(db) is True

    assert v165.rollback(db) is True
    assert _status_counts(db) == {'pending': 3, 'completed': 1, 'failed': 1}

    conn = sqlite3.connect(str(db))
    try:
        leftovers = conn.execute(
            'SELECT COUNT(*) FROM "{0}" WHERE error_message IS NOT NULL '
            'OR (status = ? AND completed_at IS NOT NULL AND id NOT IN (4, 5))'
            .format(v165.TABLE), ('cancelled',),
        ).fetchone()[0]
    finally:
        conn.close()
    assert leftovers == 0


def test_v165_verify_passes_when_table_retired(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = _make_app_db(tmp_path / 'app.db')
    conn = sqlite3.connect(str(db))
    conn.execute('DROP TABLE "{0}"'.format(v165.TABLE))
    conn.commit()
    conn.close()

    assert v165.verify(db) is True


# ─────────────────────────────────────────────────────────────────────────────
# 跨库投影（Phase 2b）
# ─────────────────────────────────────────────────────────────────────────────

def test_projection_copies_both_sources(tmp_path, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    app_db = _make_app_db(tmp_path / 'app.db',
                          executions=_exec_rows(), archive=_archive_rows())
    plat_db = platform_db

    report = ledger.project(str(app_db), str(plat_db))

    assert report['found'] == 7
    assert report['projected'] == 7
    assert report['dry_run'] is False
    assert report['missing_after'] == []

    events = _events(plat_db)
    assert len(events) == 7
    assert {e['event_type'] for e in events} == {ledger.EVENT_TYPE}

    ids = {e['id'] for e in events}
    assert 'gen1-execution:1' in ids
    assert 'gen1-execution:5' in ids
    assert 'gen1-archive:1' in ids
    assert 'gen1-archive:2' in ids

    by_id = {e['id']: e for e in events}
    # task_id 有值 → 归并到同一条计划任务；无值 → 按行派生独立 task_id
    assert by_id['gen1-execution:1']['task_id'] == 'gen1-scheduled-task:101'
    assert by_id['gen1-execution:2']['task_id'] == 'gen1-execution:2'
    assert by_id['gen1-archive:1']['task_id'] == 'gen1-scheduled-task:201'
    assert by_id['gen1-execution:4']['to_status'] == 'completed'
    assert by_id['gen1-execution:3']['to_status'] == 'running'

    payload = json.loads(by_id['gen1-archive:1']['payload'])
    assert payload['status'] == 'completed'
    assert payload['archived_at'] == '2026-09-01 00:00:00'
    assert by_id['gen1-archive:1']['occurred_at'] == '2026-08-01 00:00:00'


def test_projection_is_idempotent(tmp_path, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    app_db = _make_app_db(tmp_path / 'app.db',
                          executions=_exec_rows(), archive=_archive_rows())
    plat_db = platform_db

    first = ledger.project(str(app_db), str(plat_db))
    assert first['projected'] == 7

    second = ledger.project(str(app_db), str(plat_db))
    assert second['projected'] == 0
    assert second['would_project'] == 0
    assert second['already_present'] == 7
    assert len(_events(plat_db)) == 7


def test_projection_dry_run_does_not_write(tmp_path, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    app_db = _make_app_db(tmp_path / 'app.db',
                          executions=_exec_rows(), archive=_archive_rows())
    plat_db = platform_db

    report = ledger.project(str(app_db), str(plat_db), dry_run=True)
    assert report['dry_run'] is True
    assert report['would_project'] == 7
    assert report['projected'] == 0
    assert _events(plat_db) == []


def test_projection_strict_exit_code(tmp_path, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    app_db = _make_app_db(tmp_path / 'app.db', executions=_exec_rows())
    plat_db = platform_db

    base = ['--app-db', str(app_db), '--platform-db', str(plat_db)]
    assert ledger.main(base + ['--dry-run', '--strict']) == 1
    assert ledger.main(base + ['--dry-run']) == 0
    assert ledger.main(base) == 0
    assert len(_events(plat_db)) == 5


def test_projection_errors_return_exit_2(tmp_path, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    plat_db = platform_db
    missing_app = tmp_path / 'not-exists.db'

    assert ledger.main(
        ['--app-db', str(missing_app), '--platform-db', str(plat_db)]) == 2

    app_db = _make_app_db(tmp_path / 'app.db', executions=_exec_rows())
    bare_plat = tmp_path / 'bare.db'
    sqlite3.connect(str(bare_plat)).close()
    assert ledger.main(
        ['--app-db', str(app_db), '--platform-db', str(bare_plat)]) == 2


def test_projection_handles_missing_source_tables(tmp_path, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    app_db = tmp_path / 'empty.db'
    sqlite3.connect(str(app_db)).close()
    plat_db = platform_db

    report = ledger.project(str(app_db), str(plat_db))
    assert report['found'] == 0
    assert report['projected'] == 0
    assert report['sources']['execution']['exists'] is False
    assert report['sources']['archive']['exists'] is False
    assert ledger.main(
        ['--app-db', str(app_db), '--platform-db', str(plat_db)]) == 0


# ─────────────────────────────────────────────────────────────────────────────
# v166 退役
# ─────────────────────────────────────────────────────────────────────────────

def test_v166_refuses_drop_when_rows_remain(tmp_path, monkeypatch):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    monkeypatch.delenv(v166.ALLOW_ENV, raising=False)
    db = _make_app_db(tmp_path / 'app.db',
                      executions=_exec_rows(), archive=_archive_rows())

    assert v166.migrate(db) is False
    assert _table_exists(db, v165.TABLE)
    assert _table_exists(db, ARCHIVE_TABLE)


def test_v166_drops_tables_after_projection(tmp_path, monkeypatch, platform_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    app_db = _make_app_db(tmp_path / 'app.db',
                          executions=_exec_rows(), archive=_archive_rows())
    plat_db = platform_db

    assert ledger.project(str(app_db), str(plat_db))['projected'] == 7

    monkeypatch.setenv(v166.ALLOW_ENV, '1')
    assert v166.migrate(app_db) is True
    assert v166.verify(app_db) is True
    assert not _table_exists(app_db, v165.TABLE)
    assert not _table_exists(app_db, ARCHIVE_TABLE)
    assert not _table_exists(app_db, v165.TABLE + v166.BACKUP_SUFFIX)
    assert not _table_exists(app_db, ARCHIVE_TABLE + v166.BACKUP_SUFFIX)

    assert len(_events(plat_db)) == 7  # 数据已转存事件账


def test_v166_is_idempotent_when_tables_absent(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = _make_app_db(tmp_path / 'app.db')
    conn = sqlite3.connect(str(db))
    conn.execute('DROP TABLE "{0}"'.format(v165.TABLE))
    conn.execute('DROP TABLE "{0}"'.format(ARCHIVE_TABLE))
    conn.commit()
    conn.close()

    assert v166.migrate(db) is True
    assert v166.verify(db) is True


def test_v166_rollback_recreates_empty_table(tmp_path, monkeypatch):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = _make_app_db(tmp_path / 'app.db', executions=_exec_rows())
    monkeypatch.setenv(v166.ALLOW_ENV, '1')
    assert v166.migrate(db) is True
    assert not _table_exists(db, v165.TABLE)

    assert v166.rollback(db) is True
    assert _table_exists(db, v165.TABLE)
    assert _scalar(db, 'SELECT COUNT(*) FROM "{0}"'.format(v165.TABLE)) == 0
    # archive 不回滚（结构与数据均由 v158 负责）
    assert not _table_exists(db, ARCHIVE_TABLE)


# ─────────────────────────────────────────────────────────────────────────────
# B. 决策-生效对账 CLI（B3）
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def build_task_db(tmp_path, _task_db_template):
    """任务库工厂：复制模板，可按需注入一条已完成任务行。"""
    from meta.core.datasource import _clear_data_source_cache_for_testing
    from meta.tests.shared.db_schema import copy_sqlite_template

    def _build(*, with_done_task=False):
        dest = tmp_path / 'b3_cli.db'
        copy_sqlite_template(_task_db_template, dest)
        _clear_data_source_cache_for_testing()
        if with_done_task:
            from datetime import datetime

            now = datetime.now().isoformat(timespec="seconds")
            conn = sqlite3.connect(str(dest))
            try:
                conn.execute(
                    "INSERT INTO tasks (id, title, type, status, executor_type, "
                    "created_at, updated_at) VALUES (?, ?, 'approval', 'done', 'system', ?, ?)",
                    ("T-BAD", "审批任务", now, now),
                )
                conn.commit()
            finally:
                conn.close()
        return str(dest)

    return _build


def test_TC_B3CLI_001_库不存在退出2(tmp_path):
    assert main(["--db", str(tmp_path / "missing.db")]) == 2


def test_TC_B3CLI_002_干净库退出0(tmp_path, capsys, build_task_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = build_task_db()

    assert main(["--db", db]) == 0
    assert "[OK] 无发现" in capsys.readouterr().out


def test_TC_B3CLI_003_strict有发现退出1(tmp_path, capsys, build_task_db):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='任务台账迁移/投影 CLI 以 sqlite3 文件路径为入参，SQLite 文件契约专有')
    db = build_task_db(with_done_task=True)
    capsys.readouterr()          # 丢弃建库阶段的 datasource 写告警，避免污染 JSON 解析

    assert main(["--db", db, "--strict", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["findings"][0]["kind"] == "done_without_effect"


def test_TC_B3CLI_004_注入参数非法退出2(tmp_path, capsys, build_task_db):
    db = build_task_db()

    assert main(["--db", db, "--current-statuses-json", "{not json"]) == 2
    assert "[ERROR]" in capsys.readouterr().out