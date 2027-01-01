# -*- coding: utf-8 -*-
"""v464 - PII 访问审计表、揭示授权表与权限播种（子规格 D-PII-07/08）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §7 / §10

动作:
  1. 建 `access_audit_logs`（只追加）+ 三个查询索引；
  2. 建 `pii_reveal_grants`（L4 一次性授权，P1 消费）+ token_hash 唯一索引；
  3. 建 BEFORE UPDATE/DELETE 触发器，禁止篡改审计；
  4. 播种解密/敏感读取权限码（单段 `{bo}:{action}`，幂等）；
  5. 补齐 `*_last4` 派生列（PRAGMA 判列，幂等）。

回滚:
  列保留（SQLite 删列需重建表）；审计表与触发器**不删除**（审计不可逆）。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v464__access_audit_log'

AUDIT_TABLE = 'access_audit_logs'
GRANT_TABLE = 'pii_reveal_grants'

#: 权限码播种：(code, 中文名)。resource_type/action 由 code 拆分。
PERMISSIONS = (
    ('person_identification:decrypt', '证件号解密（单次揭示）'),
    ('person_bank_account:decrypt', '银行账号/IBAN 解密（单次揭示）'),
    ('dependent:read', '家庭成员明细读取'),
    ('person_document:sensitive_read', '敏感文书读取'),
    ('access_audit:read', 'PII 访问审计查询'),
)

#: 末四位派生列（与 sync_schema 快照一致）
LAST4_COLUMNS = {
    'person_identifications': {'id_number_last4': 'VARCHAR(8)'},
    'person_bank_accounts': {
        'account_no_last4': 'VARCHAR(8)',
        'iban_last4': 'VARCHAR(8)',
    },
}

_AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS access_audit_logs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id             INTEGER NOT NULL,
    user_id               INTEGER,
    user_name             TEXT    NOT NULL DEFAULT '',
    action                TEXT    NOT NULL,
    object_type           TEXT    NOT NULL,
    object_id             INTEGER,
    field_name            TEXT    NOT NULL DEFAULT '',
    purpose_code          TEXT    NOT NULL,
    reason                TEXT    NOT NULL DEFAULT '',
    result                TEXT    NOT NULL,
    deny_reason           TEXT    NOT NULL DEFAULT '',
    ip_address            TEXT    NOT NULL DEFAULT '',
    user_agent            TEXT    NOT NULL DEFAULT '',
    trace_id              TEXT    NOT NULL DEFAULT '',
    request_id            TEXT    NOT NULL DEFAULT '',
    approval_instance_id  INTEGER,
    created_at            TEXT    NOT NULL
)
"""

_AUDIT_INDEXES = (
    'CREATE INDEX IF NOT EXISTS ix_access_audit_tenant_time '
    'ON access_audit_logs (tenant_id, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_access_audit_user_time '
    'ON access_audit_logs (tenant_id, user_id, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_access_audit_object '
    'ON access_audit_logs (tenant_id, object_type, object_id)',
)

_GRANT_DDL = """
CREATE TABLE IF NOT EXISTS pii_reveal_grants (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id             INTEGER NOT NULL,
    user_id               INTEGER NOT NULL,
    object_type           TEXT    NOT NULL,
    object_id             INTEGER,
    field_name            TEXT    NOT NULL,
    purpose_code          TEXT    NOT NULL,
    approval_instance_id  INTEGER,
    token_hash            TEXT    NOT NULL,
    expires_at            TEXT    NOT NULL,
    used_at               TEXT,
    created_at            TEXT    NOT NULL
)
"""

_GRANT_INDEX = ('CREATE UNIQUE INDEX IF NOT EXISTS ux_pii_grant_token '
                'ON pii_reveal_grants (token_hash)')

_IMMUTABLE_TRIGGERS = (
    ('trg_access_audit_no_update',
     "CREATE TRIGGER IF NOT EXISTS trg_access_audit_no_update "
     "BEFORE UPDATE ON access_audit_logs BEGIN "
     "SELECT RAISE(ABORT, 'access_audit_logs is append-only'); END"),
    ('trg_access_audit_no_delete',
     "CREATE TRIGGER IF NOT EXISTS trg_access_audit_no_delete "
     "BEFORE DELETE ON access_audit_logs BEGIN "
     "SELECT RAISE(ABORT, 'access_audit_logs is append-only'); END"),
)


def _table_exists(conn, name):
    from meta.migrations import _migration_schema as _ms
    return _ms.has_table(conn, name)


def _column_info(conn, table):
    from meta.migrations import _migration_schema as _ms
    if not _ms.has_table(conn, table):
        return {}
    return {name: {} for name in _ms.table_columns(conn, table)}


def _do_columns(conn):
    for table, columns in LAST4_COLUMNS.items():
        if not _table_exists(conn, table):
            print('  - [SKIP] 缺表 %s，跳过补列' % table)
            continue
        info = _column_info(conn, table)
        for name, ddl in columns.items():
            if name in info:
                print('  - [SKIP] 列 %s.%s 已存在' % (table, name))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
            print('  - [ALTER] 列 %s.%s' % (table, name))


def _do_permissions(conn):
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] 缺 permissions 表，跳过权限播种')
        return
    created = 0
    for code, name in PERMISSIONS:
        resource_type, action = code.split(':', 1)
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', [code, name, resource_type, action])
        if cur.rowcount and cur.rowcount > 0:
            created += 1
    print('  - [SEED] 新增权限 %d 条' % created)


def migrate_conn(conn):
    print('[v464] PII 访问审计与揭示授权')
    try:
        conn.execute(_AUDIT_DDL)
        for ddl in _AUDIT_INDEXES:
            conn.execute(ddl)
        conn.execute(_GRANT_DDL)
        conn.execute(_GRANT_INDEX)
        for name, ddl in _IMMUTABLE_TRIGGERS:
            conn.execute(ddl)
            print('  - [TRIGGER] %s' % name)
        _do_permissions(conn)
        _do_columns(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    from meta.migrations import _migration_schema as _ms
    checks = {
        'table.%s' % AUDIT_TABLE: _table_exists(conn, AUDIT_TABLE),
        'table.%s' % GRANT_TABLE: _table_exists(conn, GRANT_TABLE),
    }
    triggers = set(_ms.trigger_names(conn))
    for name, _ in _IMMUTABLE_TRIGGERS:
        checks['trigger.%s' % name] = name in triggers
    for table, columns in LAST4_COLUMNS.items():
        info = _column_info(conn, table)
        for name in columns:
            checks['%s.%s' % (table, name)] = name in info
    if _table_exists(conn, 'permissions'):
        for code, _ in PERMISSIONS:
            exists = conn.execute(
                'SELECT 1 FROM permissions WHERE code=?', [code]).fetchone()
            checks['permission.%s' % code] = bool(exists)
    return {'ok': all(checks.values()), 'checks': checks}


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    print('[v464 rollback] 审计表/触发器不删除；末四位列保留（SQLite 删列需重建表）')
    return True


def rollback(db_path):
    return rollback_conn(None)


downgrade = rollback