# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库自建作业表并直连验证种子/幂等。
# ALLOW_RAW_SQL: 迁移测试在隔离库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v512：HCM 假勤全量作业定义播种。"""

import json

from meta.migrations import v512__hcm_accrual_job_definitions as v512
from meta.tests.test_db_support import new_compat_conn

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
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in JOB_DDL:
        conn.execute(ddl)
    conn.commit()
    return conn


def _jobs(conn):
    return {row[0]: row[1:] for row in conn.execute(
        'SELECT code, id, status, default_params FROM job_definitions')}


def _triggers(conn):
    return {row[0]: row[1:] for row in conn.execute(
        'SELECT job_id, trigger_type, cron_expr, enabled FROM job_triggers')}


def test_migrate_seeds_disabled_jobs_and_triggers(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v512.migrate_conn(conn) is True

        jobs = _jobs(conn)
        assert set(jobs) == {job['code'] for job in v512.JOBS}
        triggers = _triggers(conn)
        for job in v512.JOBS:
            job_id, status, default_params = jobs[job['code']]
            assert status == 'disabled'
            params = json.loads(default_params)
            assert params['action_id'] == job['action_id']
            assert params['permissions'] == [job['permission']]
            assert triggers[job_id][0] == 'cron'
            assert triggers[job_id][1] == job['cron']
            assert triggers[job_id][2] == 0
        assert v512.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v512.migrate_conn(conn) is True
        assert v512.migrate_conn(conn) is True
        assert conn.execute('SELECT COUNT(*) FROM job_definitions').fetchone()[0] == len(v512.JOBS)
        assert conn.execute('SELECT COUNT(*) FROM job_triggers').fetchone()[0] == len(v512.JOBS)
    finally:
        conn.close()


def test_migrate_keeps_existing_job_state(tmp_path):
    """已存在同 code 作业时只补触发器，不覆盖运维改过的启停状态。"""
    conn = _make_db(tmp_path)
    try:
        job = v512.JOBS[0]
        conn.execute(
            "INSERT INTO job_definitions (code, name, executor_type, handler, "
            "params_schema, default_params, status) VALUES (?, ?, 'python', "
            "'bo_action', '{}', ?, 'enabled')",
            [job['code'], job['name'], v512._default_params(job)])
        conn.commit()

        assert v512.migrate_conn(conn) is True
        assert _jobs(conn)[job['code']][1] == 'enabled'
    finally:
        conn.close()


def test_verify_detects_enabled_trigger(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v512.migrate_conn(conn) is True
        conn.execute('UPDATE job_triggers SET enabled=1')
        conn.commit()
        assert v512.verify_conn(conn) is False
    finally:
        conn.close()
