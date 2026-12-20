# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移拥有控制面 governance_change_requests / governance_change_request_targets 的 DDL 与索引（runtime-managed，不进 schema 基线）。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的索引/表与权限种子（生产不执行 down migration）。
"""v633 — 统一变更控制面表 governance_change_requests / governance_change_request_targets 与治理权限种子（PR-1.1 / TG-1.1）。

范围：
  1. 新建 governance_change_requests（变更请求头，只存编排/引用/白名单摘要，不存 payload）；
  2. 新建 governance_change_request_targets（目标租户/环境/环与既有账本引用）；
  3. 按全局唯一/幂等键/检索维度建索引（契约见 spec §4.3.1–§4.3.2）；
  4. 补种治理权限码 governance:approve / governance:admin 与专用角色 release_approver
     （权限码 owner=meta/core/governance_permissions_contract.py，不散落硬编码）；
  5. 与 meta/schemas/governance_change_requests.yaml、governance_change_request_targets.yaml 字段声明一致。

幂等：CREATE TABLE/INDEX IF NOT EXISTS；权限/角色按 code 幂等补种。
回滚：删除索引/表与本次新增的权限码/角色授权（仅测试/开发库）。
PG：migrate_pg 以 CREATE TABLE/INDEX IF NOT EXISTS 兜底冷建并补种权限/角色。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Tuple

from meta.core import governance_permissions_contract as gov_perm
from meta.migrations import _seed_helper as seed_helper

TABLE = 'governance_change_requests'
TABLE_TARGETS = 'governance_change_request_targets'
TABLES: Tuple[str, ...] = (TABLE, TABLE_TARGETS)

REQUIRED_COLUMNS: Tuple[str, ...] = (
    'id', 'change_code', 'change_type', 'title', 'publisher', 'namespace',
    'package_code', 'package_version', 'artifact_sha256', 'plan_hash',
    'plan_summary_json', 'risk_level', 'status', 'tenant_id', 'env',
    'requested_by', 'requested_by_type', 'source_system', 'external_ref',
    'approval_request_id', 'rollout_plan_id', 'created_at', 'submitted_at',
    'decided_at', 'finished_at', 'updated_at', 'request_idempotency_key',
    'execute_idempotency_key',
)

REQUIRED_COLUMNS_TARGETS: Tuple[str, ...] = (
    'id', 'change_request_id', 'tenant_id', 'env', 'ring_code', 'status',
    'package_deployment_id', 'seed_deployment_id', 'installation_id',
    'release_id', 'result_ref', 'rollout_step_id', 'error_code',
    'error_summary', 'started_at', 'finished_at',
)

REQUIRED_COLUMNS_BY_TABLE = {
    TABLE: REQUIRED_COLUMNS,
    TABLE_TARGETS: REQUIRED_COLUMNS_TARGETS,
}

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_governance_change_requests_code',
    'uq_governance_change_requests_request_idem',
    'uq_governance_change_requests_execute_idem',
    'idx_governance_change_requests_tenant_env_status',
    'idx_governance_change_requests_status_updated',
    'idx_governance_change_requests_package',
    'uq_governance_change_request_targets_identity',
    'idx_governance_change_request_targets_tenant_env_status',
)

EXPECTED_INDEXES_BY_TABLE = {
    TABLE: (
        'uq_governance_change_requests_code',
        'uq_governance_change_requests_request_idem',
        'uq_governance_change_requests_execute_idem',
        'idx_governance_change_requests_tenant_env_status',
        'idx_governance_change_requests_status_updated',
        'idx_governance_change_requests_package',
    ),
    TABLE_TARGETS: (
        'uq_governance_change_request_targets_identity',
        'idx_governance_change_request_targets_tenant_env_status',
    ),
}

_PERMISSION_NAMES = {
    'governance:approve': '变更审批（release_approver 专用）',
    'governance:admin': '治理控制面管理',
}
#: 本迁移仅补种 governance:*（registry:publish 随 registry 迁移补种）
PERMISSIONS: Tuple[Tuple[str, str], ...] = tuple(
    (code, _PERMISSION_NAMES[code])
    for code in gov_perm.GOVERNANCE_PERMISSION_CODES
    if code in _PERMISSION_NAMES
)

ROLE_CODE = 'release_approver'
ROLE_NAME = '发布审批人'
ROLE_DESCRIPTION = gov_perm.GOVERNANCE_ROLE_DESCRIPTIONS.get(
    ROLE_CODE, '发布审批人（独立于变更申请/执行人）')
ROLE_PERMISSIONS: Tuple[str, ...] = tuple(
    gov_perm.GOVERNANCE_ROLE_PERMISSIONS.get(ROLE_CODE, ()))

_CREATE_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS governance_change_requests (
    id                       INTEGER PRIMARY KEY,
    change_code              TEXT NOT NULL,
    change_type              TEXT NOT NULL,
    title                    TEXT NOT NULL DEFAULT '',
    publisher                TEXT,
    namespace                TEXT,
    package_code             TEXT,
    package_version          TEXT,
    artifact_sha256          TEXT,
    plan_hash                TEXT,
    plan_summary_json        TEXT NOT NULL DEFAULT '{}',
    risk_level               TEXT NOT NULL DEFAULT 'low',
    status                   TEXT NOT NULL DEFAULT 'draft',
    tenant_id                INTEGER NOT NULL DEFAULT 0,
    env                      TEXT NOT NULL DEFAULT 'default',
    requested_by             TEXT NOT NULL,
    requested_by_type        TEXT NOT NULL DEFAULT 'user',
    source_system            TEXT,
    external_ref             TEXT,
    approval_request_id      INTEGER,
    rollout_plan_id          INTEGER,
    created_at               DATETIME,
    submitted_at             DATETIME,
    decided_at               DATETIME,
    finished_at              DATETIME,
    updated_at               DATETIME,
    request_idempotency_key  TEXT,
    execute_idempotency_key  TEXT
)
"""

_CREATE_TABLE_TARGETS_SQLITE = """
CREATE TABLE IF NOT EXISTS governance_change_request_targets (
    id                     INTEGER PRIMARY KEY,
    change_request_id      INTEGER NOT NULL,
    tenant_id              INTEGER NOT NULL DEFAULT 0,
    env                    TEXT NOT NULL DEFAULT 'default',
    ring_code              TEXT,
    status                 TEXT NOT NULL DEFAULT 'pending',
    package_deployment_id  INTEGER,
    seed_deployment_id     INTEGER,
    installation_id        INTEGER,
    release_id             TEXT,
    result_ref             TEXT,
    rollout_step_id        INTEGER,
    error_code             TEXT,
    error_summary          TEXT,
    started_at             DATETIME,
    finished_at            DATETIME
)
"""

_CREATE_TABLE_PG = """
CREATE TABLE IF NOT EXISTS governance_change_requests (
    id                       BIGSERIAL PRIMARY KEY,
    change_code              VARCHAR(64) NOT NULL,
    change_type              VARCHAR(32) NOT NULL,
    title                    VARCHAR(200) NOT NULL DEFAULT '',
    publisher                VARCHAR(64),
    namespace                VARCHAR(64),
    package_code             VARCHAR(64),
    package_version          VARCHAR(32),
    artifact_sha256          VARCHAR(64),
    plan_hash                VARCHAR(64),
    plan_summary_json        JSONB NOT NULL DEFAULT '{}',
    risk_level               VARCHAR(16) NOT NULL DEFAULT 'low',
    status                   VARCHAR(24) NOT NULL DEFAULT 'draft',
    tenant_id                INTEGER NOT NULL DEFAULT 0,
    env                      VARCHAR(16) NOT NULL DEFAULT 'default',
    requested_by             VARCHAR(64) NOT NULL,
    requested_by_type        VARCHAR(16) NOT NULL DEFAULT 'user',
    source_system            VARCHAR(64),
    external_ref             VARCHAR(128),
    approval_request_id      BIGINT,
    rollout_plan_id          BIGINT,
    created_at               TIMESTAMPTZ,
    submitted_at             TIMESTAMPTZ,
    decided_at               TIMESTAMPTZ,
    finished_at              TIMESTAMPTZ,
    updated_at               TIMESTAMPTZ,
    request_idempotency_key  VARCHAR(128),
    execute_idempotency_key  VARCHAR(128)
)
"""

_CREATE_TABLE_TARGETS_PG = """
CREATE TABLE IF NOT EXISTS governance_change_request_targets (
    id                     BIGSERIAL PRIMARY KEY,
    change_request_id      BIGINT NOT NULL,
    tenant_id              INTEGER NOT NULL DEFAULT 0,
    env                    VARCHAR(16) NOT NULL DEFAULT 'default',
    ring_code              VARCHAR(24),
    status                 VARCHAR(24) NOT NULL DEFAULT 'pending',
    package_deployment_id  BIGINT,
    seed_deployment_id     BIGINT,
    installation_id        BIGINT,
    release_id             VARCHAR(64),
    result_ref             VARCHAR(256),
    rollout_step_id        BIGINT,
    error_code             VARCHAR(48),
    error_summary          VARCHAR(500),
    started_at             TIMESTAMPTZ,
    finished_at            TIMESTAMPTZ
)
"""

_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_change_requests_code "
    "ON governance_change_requests(change_code)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_change_requests_request_idem "
    "ON governance_change_requests(tenant_id, request_idempotency_key)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_change_requests_execute_idem "
    "ON governance_change_requests(tenant_id, execute_idempotency_key)",
    "CREATE INDEX IF NOT EXISTS idx_governance_change_requests_tenant_env_status "
    "ON governance_change_requests(tenant_id, env, status)",
    "CREATE INDEX IF NOT EXISTS idx_governance_change_requests_status_updated "
    "ON governance_change_requests(status, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_governance_change_requests_package "
    "ON governance_change_requests(package_code, package_version)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_governance_change_request_targets_identity "
    "ON governance_change_request_targets(change_request_id, tenant_id, env)",
    "CREATE INDEX IF NOT EXISTS idx_governance_change_request_targets_tenant_env_status "
    "ON governance_change_request_targets(tenant_id, env, status)",
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _ensure_permissions_and_role(conn) -> None:
    seed_helper.ensure_permissions(conn, PERMISSIONS)
    from meta.migrations._migration_schema import has_table, table_columns

    if not (has_table(conn, 'permission_sets')
            and has_table(conn, 'permission_set_permissions')
            and has_table(conn, 'permissions')):
        print('  - [SKIP] permission_sets/permission_set_permissions/permissions 不存在')
        return
    row = conn.execute(
        'SELECT id FROM permission_sets WHERE code = ?', (ROLE_CODE,)).fetchone()
    if row is None:
        cols = set(table_columns(conn, 'permission_sets'))
        payload = {
            'code': ROLE_CODE,
            'name': ROLE_NAME,
            'description': ROLE_DESCRIPTION,
            'is_active': 1,
            'is_system': 0,
            'created_at': _now(),
        }
        if 'created_by' in cols:
            payload['created_by'] = 'v633_seed'
        keys = [key for key in payload if key in cols]
        cursor = conn.execute(
            'INSERT INTO permission_sets (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            tuple(payload[key] for key in keys))
        role_id = cursor.lastrowid
        if role_id is None:
            role_id = conn.execute(
                'SELECT id FROM permission_sets WHERE code = ?',
                (ROLE_CODE,)).fetchone()[0]
    else:
        role_id = row[0]

    psp_cols = set(table_columns(conn, 'permission_set_permissions'))
    id_col = 'permission_set_id' if 'permission_set_id' in psp_cols else (
        'role_id' if 'role_id' in psp_cols else None)
    if id_col is None:
        print('  - [SKIP] permission_set_permissions 缺 permission_set_id/role_id 列')
        return
    for code in ROLE_PERMISSIONS:
        prow = conn.execute(
            'SELECT id FROM permissions WHERE code = ?', (code,)).fetchone()
        if prow is None:
            continue
        existing = conn.execute(
            'SELECT 1 FROM permission_set_permissions WHERE %s = ? '
            'AND permission_id = ?' % id_col, (role_id, prow[0])).fetchone()
        if existing:
            continue
        insert_cols = [id_col, 'permission_id']
        values = [role_id, prow[0]]
        if 'granted' in psp_cols:
            insert_cols.append('granted')
            values.append(1)
        if 'created_at' in psp_cols:
            insert_cols.append('created_at')
            values.append(_now())
        conn.execute(
            'INSERT INTO permission_set_permissions (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            tuple(values))


def _verify_permissions_and_role(conn) -> list:
    problems = seed_helper.verify_permissions(
        conn, [code for code, _ in PERMISSIONS])
    from meta.migrations._migration_schema import has_table, table_columns

    if not has_table(conn, 'permission_sets'):
        return problems
    row = conn.execute(
        'SELECT id, is_active FROM permission_sets WHERE code = ?',
        (ROLE_CODE,)).fetchone()
    if row is None:
        return problems + ['缺角色: %s' % ROLE_CODE]
    if int(row[1] or 0) != 1:
        problems.append('角色未启用: %s' % ROLE_CODE)
    if not has_table(conn, 'permission_set_permissions'):
        return problems
    psp_cols = set(table_columns(conn, 'permission_set_permissions'))
    id_col = 'permission_set_id' if 'permission_set_id' in psp_cols else (
        'role_id' if 'role_id' in psp_cols else None)
    if id_col is None:
        return problems
    for code in ROLE_PERMISSIONS:
        prow = conn.execute(
            'SELECT id FROM permissions WHERE code = ?', (code,)).fetchone()
        if prow is None:
            problems.append('缺权限码行: %s' % code)
            continue
        grant = conn.execute(
            'SELECT granted FROM permission_set_permissions WHERE %s = ? '
            'AND permission_id = ?' % id_col, (row[0], prow[0])).fetchone()
        if grant is None or ('granted' in psp_cols and int(grant[0] or 0) != 1):
            problems.append('角色 %s 缺授权: %s' % (ROLE_CODE, code))
    return problems


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v633] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        conn.execute(_CREATE_TABLE_SQLITE)
        conn.execute(_CREATE_TABLE_TARGETS_SQLITE)
        for index_sql in _INDEX_SQL:
            conn.execute(index_sql)
        _ensure_permissions_and_role(conn)
        conn.commit()
        print('[v633] 完成: governance_change_requests/governance_change_request_targets 与治理权限/角色就绪')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v633 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        from meta.migrations._migration_schema import (
            has_table, index_names, table_columns,
        )
        for table in TABLES:
            if not has_table(conn, table):
                print('[v633 verify] FAIL: 缺表 {0}'.format(table))
                return False
            columns = set(table_columns(conn, table))
            missing = [
                col for col in REQUIRED_COLUMNS_BY_TABLE[table]
                if col not in columns]
            if missing:
                print('[v633 verify] FAIL: {0} 缺列 {1}'.format(
                    table, ', '.join(missing)))
                return False
            indexes = set(index_names(conn, table))
            missing_idx = [
                idx for idx in EXPECTED_INDEXES_BY_TABLE[table]
                if idx not in indexes]
            if missing_idx:
                print('[v633 verify] FAIL: {0} 缺索引 {1}'.format(
                    table, ', '.join(missing_idx)))
                return False
        problems = _verify_permissions_and_role(conn)
        if problems:
            print('[v633 verify] FAIL: {0}'.format('; '.join(problems)))
            return False
        print('[v633 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        from meta.migrations._migration_schema import has_table, table_columns

        for index_name in EXPECTED_INDEXES:
            conn.execute("DROP INDEX IF EXISTS {0}".format(index_name))
        for table in reversed(TABLES):
            conn.execute("DROP TABLE IF EXISTS {0}".format(table))
        if has_table(conn, 'permission_sets'):
            row = conn.execute(
                'SELECT id FROM permission_sets WHERE code = ?',
                (ROLE_CODE,)).fetchone()
            if row is not None and has_table(conn, 'permission_set_permissions'):
                psp_cols = set(table_columns(conn, 'permission_set_permissions'))
                id_col = 'permission_set_id' if 'permission_set_id' in psp_cols else (
                    'role_id' if 'role_id' in psp_cols else None)
                if id_col:
                    conn.execute(
                        'DELETE FROM permission_set_permissions WHERE %s = ?'
                        % id_col, (row[0],))
                conn.execute(
                    'DELETE FROM permission_sets WHERE id = ?', (row[0],))
        seed_helper.delete_permissions(conn, [code for code, _ in PERMISSIONS])
        conn.commit()
        print('[v633 rollback] 完成（删除控制面变更表与治理权限/角色）')
        return True
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：建控制面变更表/索引并补种权限/角色（runtime-managed 不进 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    conn.execute(_CREATE_TABLE_PG)
    conn.execute(_CREATE_TABLE_TARGETS_PG)
    for index_sql in _INDEX_SQL:
        conn.execute(index_sql)
    _ensure_permissions_and_role(conn)
    return True


downgrade = rollback
