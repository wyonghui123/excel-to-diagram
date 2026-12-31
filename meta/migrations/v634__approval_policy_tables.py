# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有 governance_approval_requests / governance_approval_decisions / governance_policy_decisions 的 DDL 与索引（runtime-managed，不进 schema 基线）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的索引/表（生产不执行 down migration）。
"""v634 — 审批与策略决策表 governance_approval_requests / governance_approval_decisions / governance_policy_decisions（PR-1.1 / TG-1.1）。

范围：
  1. 新建 governance_approval_requests（审批单头：quorum/plan_hash 快照/过期/状态）；
  2. 新建 governance_approval_decisions（append-only 审批票，唯一键防重复计票）；
  3. 新建 governance_policy_decisions（append-only 策略决策日志，decision_code 唯一）；
  4. 建检索/唯一索引（契约见 spec §4.3.3–§4.3.4）；
  5. 与 meta/schemas/{governance_approval_requests,governance_approval_decisions,governance_policy_decisions}.yaml
     字段声明一致；词表/状态校验归各自 *_contract.py，本表不写枚举 CHECK。

幂等：CREATE TABLE/INDEX IF NOT EXISTS。
回滚：删除索引/表（仅测试/开发库）。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

TABLE = 'governance_approval_requests'
TABLE_DECISIONS = 'governance_approval_decisions'
TABLE_POLICY = 'governance_policy_decisions'
TABLES: Tuple[str, ...] = (TABLE, TABLE_DECISIONS, TABLE_POLICY)

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'change_request_id', 'action', 'tenant_id', 'env', 'quorum_rule',
    'required_approvals', 'required_percent', 'plan_hash', 'status',
    'requested_by', 'requested_at', 'expires_at', 'decided_at', 'updated_at',
    'policy_decision_id', 'reason',
)

REQUIRED_COLUMNS_DECISIONS: Tuple[str, ...] = (
    'id', 'approval_request_id', 'approver_id', 'approver_roles', 'decision',
    'comment', 'policy_decision_id', 'created_at',
)

REQUIRED_COLUMNS_POLICY: Tuple[str, ...] = (
    'id', 'decision_code', 'change_request_id', 'action', 'subject_type',
    'subject_id', 'resource_type', 'resource_id', 'tenant_id', 'env',
    'effect', 'reason_codes_json', 'input_hash', 'policy_set_version',
    'engine', 'evaluated_at',
)

REQUIRED_COLUMNS_BY_TABLE = {
    TABLE: REQUIRED_COLUMNS,
    TABLE_DECISIONS: REQUIRED_COLUMNS_DECISIONS,
    TABLE_POLICY: REQUIRED_COLUMNS_POLICY,
}

EXPECTED_INDEXES: Tuple[str, ...] = (
    'idx_governance_approval_requests_change_action_status',
    'idx_governance_approval_requests_tenant_env_status',
    'idx_governance_approval_requests_status_expires',
    'uq_governance_approval_decisions_approver',
    'idx_governance_approval_decisions_request',
    'uq_governance_policy_decisions_code',
    'idx_governance_policy_decisions_change',
    'idx_governance_policy_decisions_subject',
)

EXPECTED_INDEXES_BY_TABLE = {
    TABLE: (
        'idx_governance_approval_requests_change_action_status',
        'idx_governance_approval_requests_tenant_env_status',
        'idx_governance_approval_requests_status_expires',
    ),
    TABLE_DECISIONS: (
        'uq_governance_approval_decisions_approver',
        'idx_governance_approval_decisions_request',
    ),
    TABLE_POLICY: (
        'uq_governance_policy_decisions_code',
        'idx_governance_policy_decisions_change',
        'idx_governance_policy_decisions_subject',
    ),
}

_CREATE_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS governance_approval_requests (
    id                  INTEGER PRIMARY KEY,
    change_request_id   INTEGER NOT NULL,
    action              TEXT NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 0,
    env                 TEXT NOT NULL DEFAULT 'default',
    quorum_rule         TEXT NOT NULL DEFAULT 'any_of',
    required_approvals  INTEGER NOT NULL DEFAULT 1,
    required_percent    INTEGER,
    plan_hash           TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',
    requested_by        TEXT NOT NULL,
    requested_at        DATETIME,
    expires_at          DATETIME,
    decided_at          DATETIME,
    updated_at          DATETIME,
    policy_decision_id  INTEGER,
    reason              TEXT NOT NULL DEFAULT ''
)
"""

_CREATE_TABLE_DECISIONS_SQLITE = """
CREATE TABLE IF NOT EXISTS governance_approval_decisions (
    id                  INTEGER PRIMARY KEY,
    approval_request_id INTEGER NOT NULL,
    approver_id         TEXT NOT NULL,
    approver_roles      TEXT NOT NULL DEFAULT '',
    decision            TEXT NOT NULL,
    comment             TEXT NOT NULL DEFAULT '',
    policy_decision_id  INTEGER,
    created_at          DATETIME
)
"""

_CREATE_TABLE_POLICY_SQLITE = """
CREATE TABLE IF NOT EXISTS governance_policy_decisions (
    id                  INTEGER PRIMARY KEY,
    decision_code       TEXT NOT NULL,
    change_request_id   INTEGER,
    action              TEXT NOT NULL,
    subject_type        TEXT NOT NULL DEFAULT 'user',
    subject_id          TEXT NOT NULL DEFAULT '',
    resource_type       TEXT NOT NULL DEFAULT '',
    resource_id         TEXT NOT NULL DEFAULT '',
    tenant_id           INTEGER,
    env                 TEXT,
    effect              TEXT NOT NULL,
    reason_codes_json   TEXT NOT NULL DEFAULT '[]',
    input_hash          TEXT NOT NULL DEFAULT '',
    policy_set_version  TEXT NOT NULL DEFAULT '',
    engine              TEXT NOT NULL DEFAULT 'builtin',
    evaluated_at        DATETIME
)
"""

_CREATE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS governance_approval_requests (
    id                  BIGSERIAL PRIMARY KEY,
    change_request_id   BIGINT NOT NULL,
    action              VARCHAR(32) NOT NULL,
    tenant_id           INTEGER NOT NULL DEFAULT 0,
    env                 VARCHAR(16) NOT NULL DEFAULT 'default',
    quorum_rule         VARCHAR(16) NOT NULL DEFAULT 'any_of',
    required_approvals  INTEGER NOT NULL DEFAULT 1,
    required_percent    INTEGER,
    plan_hash           VARCHAR(64),
    status              VARCHAR(16) NOT NULL DEFAULT 'pending',
    requested_by        VARCHAR(64) NOT NULL,
    requested_at        TIMESTAMPTZ,
    expires_at          TIMESTAMPTZ,
    decided_at          TIMESTAMPTZ,
    updated_at          TIMESTAMPTZ,
    policy_decision_id  BIGINT,
    reason              VARCHAR(500) NOT NULL DEFAULT ''
)
"""

_CREATE_TABLE_DECISIONS_PG = """
CREATE TABLE IF NOT EXISTS governance_approval_decisions (
    id                  BIGSERIAL PRIMARY KEY,
    approval_request_id BIGINT NOT NULL,
    approver_id         VARCHAR(64) NOT NULL,
    approver_roles      VARCHAR(200) NOT NULL DEFAULT '',
    decision            VARCHAR(16) NOT NULL,
    comment             VARCHAR(500) NOT NULL DEFAULT '',
    policy_decision_id  BIGINT,
    created_at          TIMESTAMPTZ
)
"""

_CREATE_TABLE_POLICY_PG = """
CREATE TABLE IF NOT EXISTS governance_policy_decisions (
    id                  BIGSERIAL PRIMARY KEY,
    decision_code       VARCHAR(64) NOT NULL,
    change_request_id   BIGINT,
    action              VARCHAR(48) NOT NULL,
    subject_type        VARCHAR(16) NOT NULL DEFAULT 'user',
    subject_id          VARCHAR(64) NOT NULL DEFAULT '',
    resource_type       VARCHAR(48) NOT NULL DEFAULT '',
    resource_id         VARCHAR(128) NOT NULL DEFAULT '',
    tenant_id           INTEGER,
    env                 VARCHAR(16),
    effect              VARCHAR(24) NOT NULL,
    reason_codes_json   JSONB NOT NULL DEFAULT '[]',
    input_hash          VARCHAR(64) NOT NULL DEFAULT '',
    policy_set_version  VARCHAR(32) NOT NULL DEFAULT '',
    engine              VARCHAR(24) NOT NULL DEFAULT 'builtin',
    evaluated_at        TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_governance_approval_requests_change_action_status "
    "ON governance_approval_requests(change_request_id, action, status)",
    "CREATE INDEX IF NOT EXISTS idx_governance_approval_requests_tenant_env_status "
    "ON governance_approval_requests(tenant_id, env, status)",
    "CREATE INDEX IF NOT EXISTS idx_governance_approval_requests_status_expires "
    "ON governance_approval_requests(status, expires_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_approval_decisions_approver "
    "ON governance_approval_decisions(approval_request_id, approver_id)",
    "CREATE INDEX IF NOT EXISTS idx_governance_approval_decisions_request "
    "ON governance_approval_decisions(approval_request_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_policy_decisions_code "
    "ON governance_policy_decisions(decision_code)",
    "CREATE INDEX IF NOT EXISTS idx_governance_policy_decisions_change "
    "ON governance_policy_decisions(change_request_id)",
    "CREATE INDEX IF NOT EXISTS idx_governance_policy_decisions_subject "
    "ON governance_policy_decisions(subject_type, subject_id, evaluated_at)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def migrate_conn(conn) -> bool:
    if getattr(conn, 'is_pg_shim', False):
        ddls = (_CREATE_TABLE_PG, _CREATE_TABLE_DECISIONS_PG, _CREATE_TABLE_POLICY_PG)
    else:
        ddls = (_CREATE_TABLE_SQLITE, _CREATE_TABLE_DECISIONS_SQLITE,
                _CREATE_TABLE_POLICY_SQLITE)
    for ddl in ddls:
        conn.execute(ddl)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    return True


def verify_conn(conn) -> bool:
    from meta.migrations._migration_schema import (
        has_table, index_names, table_columns,
    )
    for table in TABLES:
        if not has_table(conn, table):
            print('[v634 verify] FAIL: 缺表 {0}'.format(table))
            return False
        columns = set(table_columns(conn, table))
        missing = [
            col for col in REQUIRED_COLUMNS_BY_TABLE[table]
            if col not in columns]
        if missing:
            print('[v634 verify] FAIL: {0} 缺列 {1}'.format(
                table, ', '.join(missing)))
            return False
        indexes = set(index_names(conn, table))
        missing_idx = [
            idx for idx in EXPECTED_INDEXES_BY_TABLE[table]
            if idx not in indexes]
        if missing_idx:
            print('[v634 verify] FAIL: {0} 缺索引 {1}'.format(
                table, ', '.join(missing_idx)))
            return False
    print('[v634 verify] PASS')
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
        print('[v634] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v634] 完成: 审批单/审批票/策略决策表与索引就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v634 verify] FAIL: DB 不存在')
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
        print('[v634 rollback] 完成（删除审批/策略决策表）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建审批/策略决策表与索引（runtime-managed 不进 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    return migrate_conn(conn)


downgrade = rollback
