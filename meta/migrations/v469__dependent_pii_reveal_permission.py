# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移兼容 SQLite/PG 连接，sqlite_master 由兼容层翻译
"""v469 - 家庭成员 PII 揭示权限播种（spec D-PT-05）。

`dependent.full_name` / `dependent.birth_date` 在 YAML 声明了 L3 读面掩码
（``semantics.pii``）。PII 揭示目标元数据化后，二者由 ``meta.core.pii_targets``
自动派生为可揭示目标，因此需要与对象级 ``reveal_permission: dependent:decrypt``
对齐播种权限码，避免出现「派生得出、库里无码」的悬空权限。

口径:
  · 仅新增权限码，不授予任何角色（默认拒绝，按需授权）；
  · 幂等可重放：已存在则跳过。

回滚: 删除本迁移新增且无角色/权限集绑定的权限码。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v469__dependent_pii_reveal_permission'

PERMISSIONS = (
    ('dependent:decrypt', '家庭成员 PII 揭示（单次）'),
)

_BINDING_TABLES = ('role_permissions', 'permission_set_permissions')


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]
    ).fetchone())


def _do_permissions(conn):
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] 缺 permissions 表，跳过权限播种')
        return 0
    created = 0
    for code, name in PERMISSIONS:
        resource_type, action = code.split(':', 1)
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', [code, name, resource_type, action])
        if cur.rowcount and cur.rowcount > 0:
            created += 1
    print('  - [SEED] 新增权限 %d 条' % created)
    return created


def migrate_conn(conn):
    print('[v469] 家庭成员 PII 揭示权限')
    try:
        _do_permissions(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    print('[v469] 家庭成员 PII 揭示权限')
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
    if not _table_exists(conn, 'permissions'):
        return None
    for code, _ in PERMISSIONS:
        exists = conn.execute(
            'SELECT 1 FROM permissions WHERE code=?', [code]).fetchone()
        checks['permission.%s' % code] = bool(exists)
    return checks


def verify_conn(conn):
    checks = _verify_checks(conn)
    if checks is None:
        return {'ok': False, 'error': 'permissions table missing'}
    return {'ok': all(checks.values()), 'checks': checks}


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    print('[v469 rollback] 删除无绑定的家庭成员揭示权限码')
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path)
    try:
        if not _table_exists(conn, 'permissions'):
            return False
        for code, _ in PERMISSIONS:
            row = conn.execute(
                'SELECT id FROM permissions WHERE code=?', [code]).fetchone()
            if not row:
                continue
            bound = False
            for table in _BINDING_TABLES:
                if not _table_exists(conn, table):
                    continue
                hit = conn.execute(
                    'SELECT 1 FROM %s WHERE permission_id=? LIMIT 1' % table,
                    [row[0]]).fetchone()
                if hit:
                    bound = True
                    break
            if bound:
                print('  - [KEEP] %s 已有角色绑定，保留' % code)
                continue
            conn.execute('DELETE FROM permissions WHERE id=?', [row[0]])
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback