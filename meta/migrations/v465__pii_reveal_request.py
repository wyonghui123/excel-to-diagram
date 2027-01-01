# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移兼容 SQLite/PG 连接，sqlite_master 查询由兼容层翻译
"""v465 - L4 PII 揭示申请/审批权限播种（子规格 D-PII-06/08）。

依据: docs/specs/spec-hcm-pii-encryption-access-audit-2026-12-07.md §6.1 / §13

动作:
  1. 幂等播种 `person_pii:reveal_request`（发起 L4 揭示申请）；
  2. 幂等播种 `person_pii:reveal_approve`（审批 L4 揭示申请，申请人≠审批人）。

回滚:
  删除本次播种的两个权限码（授权数据与审计不在此迁移内，不受影响）。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v465__pii_reveal_request'

PERMISSIONS = (
    ('person_pii:reveal_request', '发起 L4 揭示申请'),
    ('person_pii:reveal_approve', '审批 L4 揭示申请'),
)


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]
    ).fetchone())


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
    print('[v465] L4 PII 揭示申请/审批权限')
    try:
        _do_permissions(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path):
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def _verify_checks(conn):
    checks = {}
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
    print('[v465 rollback] 删除揭示申请/审批权限码')
    if not os.path.exists(db_path):
        return True
    conn = sqlite3.connect(db_path)
    try:
        if _table_exists(conn, 'permissions'):
            for code, _ in PERMISSIONS:
                conn.execute('DELETE FROM permissions WHERE code=?', [code])
        conn.commit()
        return True
    finally:
        conn.close()


downgrade = rollback