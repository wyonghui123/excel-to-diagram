# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有 agent_principals/agent_runs/agent_tool_invocations 的 DDL 与索引（runtime-managed）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的索引/表（生产不执行 down migration）。
"""v667 — Agent 治理三表（PR-1.5 / TG-1.4，spec §4.3.7/§4.4.4/§9.2–§9.3）。

范围：
  1. agent_principals（主体：principal_code 唯一；无 token/凭证明文；credential_mode 固定 short_lived）；
  2. agent_runs（run_code 唯一；(agent_principal_id, started_at) 与 (tenant_id, env) 索引）；
  3. agent_tool_invocations（append-only 证据：仅 args_hash/摘要/度量，严禁参数原文/prompt/密钥）；
  4. 与 meta/schemas/agent_*.yaml 声明一致；状态/自治词表 owner meta/core/agent_governance_contract.py。
幂等：CREATE TABLE/INDEX IF NOT EXISTS；回滚仅删本迁移对象；PG migrate_pg 幂等冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

TABLE_PRINCIPALS = 'agent_principals'
TABLE_RUNS = 'agent_runs'
TABLE_TOOL_CALLS = 'agent_tool_invocations'
TABLES: Tuple[str, ...] = (TABLE_PRINCIPALS, TABLE_RUNS, TABLE_TOOL_CALLS)

REQUIRED_COLUMNS_BY_TABLE = {
    TABLE_PRINCIPALS: (
        'id', 'principal_code', 'principal_type', 'display_name',
        'owner_user_id', 'autonomy_level', 'scope_json', 'credential_mode',
        'status', 'created_at', 'updated_at', 'revoked_at'),
    TABLE_RUNS: (
        'id', 'run_code', 'agent_principal_id', 'parent_run_id', 'task_ref',
        'worktree', 'branch', 'commit_sha', 'tenant_id', 'env',
        'autonomy_level', 'status', 'policy_decision_id', 'change_request_id',
        'token_usage', 'cost_usd', 'tool_call_count', 'evidence_uri',
        'error_code', 'started_at', 'finished_at', 'created_at'),
    TABLE_TOOL_CALLS: (
        'id', 'agent_run_id', 'tool_name', 'args_hash', 'redacted_args_digest',
        'decision_effect', 'policy_decision_id', 'status', 'duration_ms',
        'cost_usd', 'created_at'),
}
EXPECTED_INDEXES_BY_TABLE = {
    TABLE_PRINCIPALS: (
        'uq_agent_principals_code',
        'idx_agent_principals_status_type',
    ),
    TABLE_RUNS: (
        'uq_agent_runs_run_code',
        'idx_agent_runs_principal_started',
        'idx_agent_runs_tenant_env',
        'idx_agent_runs_status',
    ),
    TABLE_TOOL_CALLS: (
        'idx_agent_tool_invocations_run',
        'idx_agent_tool_invocations_decision',
    ),
}
EXPECTED_INDEXES: Tuple[str, ...] = tuple(
    idx for group in EXPECTED_INDEXES_BY_TABLE.values() for idx in group)

_CREATE_SQLITE = (
    """
    CREATE TABLE IF NOT EXISTS agent_principals (
        id              INTEGER PRIMARY KEY,
        principal_code  TEXT NOT NULL,
        principal_type  TEXT NOT NULL DEFAULT 'agent',
        display_name    TEXT NOT NULL DEFAULT '',
        owner_user_id   TEXT NOT NULL DEFAULT '',
        autonomy_level  TEXT NOT NULL DEFAULT 'read_only',
        scope_json      TEXT NOT NULL DEFAULT '{}',
        credential_mode TEXT NOT NULL DEFAULT 'short_lived',
        status          TEXT NOT NULL DEFAULT 'active',
        created_at      DATETIME,
        updated_at      DATETIME,
        revoked_at      DATETIME
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_runs (
        id                 INTEGER PRIMARY KEY,
        run_code           TEXT NOT NULL,
        agent_principal_id INTEGER NOT NULL,
        parent_run_id      INTEGER,
        task_ref           TEXT NOT NULL DEFAULT '',
        worktree           TEXT,
        branch             TEXT,
        commit_sha         TEXT,
        tenant_id          INTEGER,
        env                TEXT,
        autonomy_level     TEXT NOT NULL DEFAULT 'read_only',
        status             TEXT NOT NULL DEFAULT 'planned',
        policy_decision_id INTEGER,
        change_request_id  INTEGER,
        token_usage        INTEGER NOT NULL DEFAULT 0,
        cost_usd           REAL NOT NULL DEFAULT 0,
        tool_call_count    INTEGER NOT NULL DEFAULT 0,
        evidence_uri       TEXT,
        error_code         TEXT,
        started_at         DATETIME,
        finished_at        DATETIME,
        created_at         DATETIME
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_tool_invocations (
        id                   INTEGER PRIMARY KEY,
        agent_run_id         INTEGER NOT NULL,
        tool_name            TEXT NOT NULL,
        args_hash            TEXT NOT NULL,
        redacted_args_digest TEXT,
        decision_effect      TEXT NOT NULL,
        policy_decision_id   INTEGER,
        status               TEXT NOT NULL,
        duration_ms          INTEGER NOT NULL DEFAULT 0,
        cost_usd             REAL,
        created_at           DATETIME
    )
    """,
)

_CREATE_PG = (
    """
    CREATE TABLE IF NOT EXISTS agent_principals (
        id              BIGSERIAL PRIMARY KEY,
        principal_code  VARCHAR(64) NOT NULL,
        principal_type  VARCHAR(16) NOT NULL DEFAULT 'agent',
        display_name    VARCHAR(120) NOT NULL DEFAULT '',
        owner_user_id   VARCHAR(64) NOT NULL DEFAULT '',
        autonomy_level  VARCHAR(24) NOT NULL DEFAULT 'read_only',
        scope_json      JSONB NOT NULL DEFAULT '{}',
        credential_mode VARCHAR(24) NOT NULL DEFAULT 'short_lived',
        status          VARCHAR(16) NOT NULL DEFAULT 'active',
        created_at      TIMESTAMPTZ,
        updated_at      TIMESTAMPTZ,
        revoked_at      TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_runs (
        id                 BIGSERIAL PRIMARY KEY,
        run_code           VARCHAR(64) NOT NULL,
        agent_principal_id BIGINT NOT NULL,
        parent_run_id      BIGINT,
        task_ref           VARCHAR(200) NOT NULL DEFAULT '',
        worktree           VARCHAR(512),
        branch             VARCHAR(256),
        commit_sha         VARCHAR(64),
        tenant_id          INTEGER,
        env                VARCHAR(16),
        autonomy_level     VARCHAR(24) NOT NULL DEFAULT 'read_only',
        status             VARCHAR(24) NOT NULL DEFAULT 'planned',
        policy_decision_id BIGINT,
        change_request_id  BIGINT,
        token_usage        INTEGER NOT NULL DEFAULT 0,
        cost_usd           DOUBLE PRECISION NOT NULL DEFAULT 0,
        tool_call_count    INTEGER NOT NULL DEFAULT 0,
        evidence_uri       VARCHAR(512),
        error_code         VARCHAR(48),
        started_at         TIMESTAMPTZ,
        finished_at        TIMESTAMPTZ,
        created_at         TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_tool_invocations (
        id                   BIGSERIAL PRIMARY KEY,
        agent_run_id         BIGINT NOT NULL,
        tool_name            VARCHAR(120) NOT NULL,
        args_hash            VARCHAR(64) NOT NULL,
        redacted_args_digest VARCHAR(256),
        decision_effect      VARCHAR(32) NOT NULL,
        policy_decision_id   BIGINT,
        status               VARCHAR(16) NOT NULL,
        duration_ms          BIGINT NOT NULL DEFAULT 0,
        cost_usd             DOUBLE PRECISION,
        created_at           TIMESTAMPTZ
    )
    """,
)

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_principals_code "
    "ON agent_principals(principal_code)",
    "CREATE INDEX IF NOT EXISTS idx_agent_principals_status_type "
    "ON agent_principals(status, principal_type)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_runs_run_code "
    "ON agent_runs(run_code)",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_principal_started "
    "ON agent_runs(agent_principal_id, started_at)",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_tenant_env "
    "ON agent_runs(tenant_id, env)",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_status "
    "ON agent_runs(status)",
    "CREATE INDEX IF NOT EXISTS idx_agent_tool_invocations_run "
    "ON agent_tool_invocations(agent_run_id)",
    "CREATE INDEX IF NOT EXISTS idx_agent_tool_invocations_decision "
    "ON agent_tool_invocations(policy_decision_id)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate_conn(conn) -> bool:
    ddls = _CREATE_PG if getattr(conn, 'is_pg_shim', False) else _CREATE_SQLITE
    for sql in ddls:
        conn.execute(sql)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    for table in TABLES:
        if not has_table(conn, table):
            print('[v667 verify] FAIL: 缺表 {0}'.format(table))
            return False
        columns = set(table_columns(conn, table))
        missing = [c for c in REQUIRED_COLUMNS_BY_TABLE[table]
                   if c not in columns]
        if missing:
            print('[v667 verify] FAIL: {0} 缺列 {1}'.format(
                table, ', '.join(missing)))
            return False
        indexes = set(index_names(conn, table))
        missing_idx = [idx for idx in EXPECTED_INDEXES_BY_TABLE[table]
                       if idx not in indexes]
        if missing_idx:
            print('[v667 verify] FAIL: {0} 缺索引 {1}'.format(
                table, ', '.join(missing_idx)))
            return False
    print('[v667 verify] PASS')
    return True


def rollback_conn(conn) -> bool:
    for index_name in EXPECTED_INDEXES:
        conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
    for table in reversed(TABLES):
        conn.execute("DROP TABLE IF EXISTS {0}".format(table))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v667] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v667] 完成: Agent 治理三表就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v667 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v667 rollback] 完成（删除 Agent 治理三表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建 Agent 治理三表与索引。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
