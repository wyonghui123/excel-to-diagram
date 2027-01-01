# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移兼容 SQLite/PG 连接，sqlite_master 与 AUTOINCREMENT 由兼容层翻译
"""v467 - PII 导出闸门：一次性下载令牌表与导出申请权限（子规格 D-PII-09 / §8）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §8 / §10

动作:
  1. 建 `pii_export_tokens`（L3 导出审批通过后签发的一次性下载令牌）；
  2. token_hash 唯一索引（明文令牌不落库）；
  3. 播种 `person_pii:export`（申请 L3 导出的独立权限）。

回滚:
  删除 `pii_export_tokens` 与 `person_pii:export` 权限（导出令牌为短生命周期凭证，
  不承载审计留痕；审计在 `access_audit_logs` 中且不可回滚）。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v467__pii_export_gate'

EXPORT_TOKEN_TABLE = 'pii_export_tokens'

#: 权限码播种：(code, 中文名)。resource_type/action 由 code 拆分。
PERMISSIONS = (
    ('person_pii:export', '申请 L3 PII 导出（审批 + 水印 + 一次性下载）'),
)

_TOKEN_DDL = """
CREATE TABLE IF NOT EXISTS pii_export_tokens (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id             INTEGER NOT NULL,
    user_id               INTEGER,
    user_name             TEXT    NOT NULL DEFAULT '',
    object_type           TEXT    NOT NULL,
    format                TEXT    NOT NULL DEFAULT 'csv',
    payload               TEXT    NOT NULL DEFAULT '{}',
    purpose_code          TEXT    NOT NULL DEFAULT '',
    approval_instance_id  TEXT,
    token_hash            TEXT    NOT NULL,
    expires_at            TEXT    NOT NULL,
    used_at               TEXT,
    created_at            TEXT    NOT NULL
)
"""

_TOKEN_INDEX = ('CREATE UNIQUE INDEX IF NOT EXISTS ux_pii_export_token '
                'ON pii_export_tokens (token_hash)')


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]
    ).fetchone())


def _seed_permissions(conn):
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
    print('[v467] PII 导出闸门（一次性下载令牌）')
    try:
        conn.execute(_TOKEN_DDL)
        conn.execute(_TOKEN_INDEX)
        print('  - [TABLE] %s' % EXPORT_TOKEN_TABLE)
        _seed_permissions(conn)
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


def _verify_checks(conn):
    checks = {
        'table.%s' % EXPORT_TOKEN_TABLE: _table_exists(conn, EXPORT_TOKEN_TABLE),
    }
    indexes = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}
    checks['index.ux_pii_export_token'] = 'ux_pii_export_token' in indexes
    if _table_exists(conn, 'permissions'):
        for code, _ in PERMISSIONS:
            exists = conn.execute(
                'SELECT 1 FROM permissions WHERE code=?', [code]).fetchone()
            checks['permission.%s' % code] = bool(exists)
    return checks


def verify_conn(conn):
    checks = _verify_checks(conn)
    return all(checks.values())


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        checks = _verify_checks(conn)
        return {'ok': all(checks.values()), 'checks': checks}
    finally:
        conn.close()


def rollback(db_path):
    print('[v467 rollback] 删除导出令牌表与 person_pii:export 权限')
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % EXPORT_TOKEN_TABLE)
        if _table_exists(conn, 'permissions'):
            for code, _ in PERMISSIONS:
                conn.execute('DELETE FROM permissions WHERE code=?', [code])
        conn.commit()
        return True
    finally:
        conn.close()


downgrade = rollback