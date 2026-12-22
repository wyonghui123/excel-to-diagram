# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v512：HCM 假勤全量作业定义播种。"""

import json
import sqlite3

from meta.migrations import v512__hcm_accrual_job_definitions as v512

#: 作业表由 v246 建（不在 generated_schema.sql 中），此处按 v246 DDL 精简建表
JOB_DDL = (
    """CREATE TABLE IF NOT EXISTS job_definitions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    code              TEXT    NOT NULL UNIQUE,
    name              TEXT    NOT NULL,
    description       TEXT,
    executor_type     TEXT    NOT NULL DEFAULT 'python',
    handler           TEXT    NOT NULL,
    params_schema     TEXT,
    default_params    TEXT,
    timeout_seconds   INTEGER NOT NULL DEFAULT 300,
    max_attempts      INTEGER NOT NULL DEFAULT 3,
    backoff_seconds   INTEGER NOT NULL DEFAULT 60,
    concurrency_group TEXT,
    record_mode       TEXT    NOT NULL DEFAULT 'all',
    status            TEXT    NOT NULL DEFAULT 'active',
    created_at        TEXT,
    updated_at        TEXT)""",
    """CREATE TABLE IF NOT EXISTS job_triggers (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id           INTEGER NOT NULL,
    trigger_type     TEXT    NOT NULL DEFAULT 'cron',
    cron_expr        TEXT,
    interval_seconds INTEGER,
    event_name       TEXT,
    params_override  TEXT,
    timezone         TEXT    NOT NULL DEFAULT 'Asia/Shanghai',
    enabled          INTEGER NOT NULL DEFAULT 1,
    next_run_at      REAL,
    last_run_at      REAL,
    created_at       TEXT)""",
)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in JOB_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _jobs(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0]: row[1:] for row in conn.execute(
            'SELECT code, id, status, default_params FROM job_definitions')}
    finally:
        conn.close()


def _triggers(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0]: row[1:] for row in conn.execute(
            'SELECT job_id, trigger_type, cron_expr, enabled FROM job_triggers')}
    finally:
        conn.close()


def test_migrate_seeds_disabled_jobs_and_triggers(tmp_path):
    db_path = _make_db(tmp_path)
    assert v512.migrate(str(db_path)) is True

    jobs = _jobs(db_path)
    assert set(jobs) == {job['code'] for job in v512.JOBS}
    triggers = _triggers(db_path)
    for job in v512.JOBS:
        job_id, status, default_params = jobs[job['code']]
        assert status == 'disabled'
        params = json.loads(default_params)
        assert params['action_id'] == job['action_id']
        assert params['permissions'] == [job['permission']]
        assert triggers[job_id][0] == 'cron'
        assert triggers[job_id][1] == job['cron']
        assert triggers[job_id][2] == 0
    assert v512.verify(str(db_path)) is True


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v512.migrate(str(db_path)) is True
    assert v512.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        job_count = conn.execute('SELECT COUNT(*) FROM job_definitions').fetchone()[0]
        trigger_count = conn.execute('SELECT COUNT(*) FROM job_triggers').fetchone()[0]
    finally:
        conn.close()
    assert job_count == len(v512.JOBS)
    assert trigger_count == len(v512.JOBS)


def test_migrate_keeps_existing_job_state(tmp_path):
    """已存在同 code 作业时只补触发器，不覆盖运维改过的启停状态。"""
    db_path = _make_db(tmp_path)
    job = v512.JOBS[0]
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO job_definitions (code, name, executor_type, handler, "
            "params_schema, default_params, status) VALUES (?, ?, 'python', "
            "'bo_action', '{}', ?, 'enabled')",
            [job['code'], job['name'], v512._default_params(job)])
        conn.commit()
    finally:
        conn.close()

    assert v512.migrate(str(db_path)) is True
    assert _jobs(db_path)[job['code']][1] == 'enabled'


def test_verify_detects_enabled_trigger(tmp_path):
    db_path = _make_db(tmp_path)
    assert v512.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('UPDATE job_triggers SET enabled=1')
        conn.commit()
    finally:
        conn.close()

    assert v512.verify(str(db_path)) is False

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
