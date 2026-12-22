# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v514：台账幂等键同形（S29）+ 作业状态归一（S32 / H14）。"""

import sqlite3

from meta.migrations import v514__hcm_ledger_key_and_job_status as v514

JOB_DDL = (
    """CREATE TABLE IF NOT EXISTS job_definitions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE,
    name          TEXT    NOT NULL DEFAULT '',
    default_params TEXT,
    status        TEXT    NOT NULL DEFAULT 'active',
    created_at    TEXT,
    updated_at    TEXT)""",
    """CREATE TABLE IF NOT EXISTS comp_time_ledgers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id   INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL DEFAULT 0,
    source_type TEXT    NOT NULL DEFAULT 'MANUAL',
    source_id   INTEGER NOT NULL DEFAULT 0,
    event_type  TEXT    NOT NULL DEFAULT 'EARN',
    expire_date DATE,
    remark      TEXT)""",
)

DDL_OLD_INDEX = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON comp_time_ledgers'
    '(tenant_id, source_type, source_id, event_type)' % v514.COMP_INDEX
)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in JOB_DDL:
            conn.execute(ddl)
        conn.execute(DDL_OLD_INDEX)
        conn.executemany(
            "INSERT INTO job_definitions (code, name, status) VALUES (?, ?, ?)",
            [('hcm_absence_accrual_run_all', '全量应计', 'disabled'),
             ('hcm_absence_expire_all', '全量到期', 'disabled'),
             ('ops_running_job', '运维在跑', 'active')])
        conn.commit()
    finally:
        conn.close()
    return db_path


def _status(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0]: row[1] for row in conn.execute(
            'SELECT code, status FROM job_definitions')}
    finally:
        conn.close()


def _index_columns(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[2] for row in conn.execute('PRAGMA index_info(%s)' % v514.COMP_INDEX)]
    finally:
        conn.close()


def test_normalizes_disabled_and_keeps_active(tmp_path):
    db_path = _make_db(tmp_path)

    assert v514.migrate(str(db_path)) is True

    assert _status(db_path) == {
        'hcm_absence_accrual_run_all': 'paused',
        'hcm_absence_expire_all': 'paused',
        'ops_running_job': 'active',
    }


def test_rebuilds_comp_time_unique_index(tmp_path):
    db_path = _make_db(tmp_path)
    assert _index_columns(db_path) == ['tenant_id', 'source_type', 'source_id', 'event_type']

    v514.migrate(str(db_path))

    assert _index_columns(db_path) == v514.EXPECTED_COLUMNS
    assert v514.verify(str(db_path)) is True


def test_batch_rows_of_many_employees_do_not_collide(tmp_path):
    """到期作业一次写多员工且 source_id=0：新键下不冲突，旧键下会冲突。"""
    db_path = _make_db(tmp_path)
    v514.migrate(str(db_path))

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executemany(
            "INSERT INTO comp_time_ledgers "
            "(tenant_id, employee_id, source_type, source_id, event_type, expire_date) "
            "VALUES (1, ?, 'JOB', 0, 'EXPIRE', '2026-03-31')",
            [(101,), (102,), (103,)])
        conn.commit()
        assert conn.execute('SELECT COUNT(*) FROM comp_time_ledgers').fetchone()[0] == 3
    finally:
        conn.close()


def test_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    v514.migrate(str(db_path))
    before = _status(db_path)

    assert v514.migrate(str(db_path)) is True
    assert _status(db_path) == before
    assert v514.verify(str(db_path)) is True


def test_verify_detects_rollback(tmp_path):
    db_path = _make_db(tmp_path)
    v514.migrate(str(db_path))

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE job_definitions SET status='disabled' "
                     "WHERE code='hcm_absence_expire_all'")
        conn.execute('DROP INDEX %s' % v514.COMP_INDEX)
        conn.execute(DDL_OLD_INDEX)
        conn.commit()
    finally:
        conn.close()

    assert v514.verify(str(db_path)) is False


def test_duplicate_gate_fails_loud(tmp_path):
    """旧键被手工丢弃后若已存在新键重复组，迁移必须报错而不是删数据。"""
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('DROP INDEX %s' % v514.COMP_INDEX)
        conn.executemany(
            "INSERT INTO comp_time_ledgers "
            "(tenant_id, employee_id, source_type, source_id, event_type, expire_date, remark) "
            "VALUES (1, 101, 'JOB', 0, 'EXPIRE', '2026-03-31', ?)",
            [('a',), ('b',)])
        conn.commit()
    finally:
        conn.close()

    try:
        v514.migrate(str(db_path))
        assert False, '应因新键重复组而失败'
    except RuntimeError as exc:
        assert '重复组' in str(exc)

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
