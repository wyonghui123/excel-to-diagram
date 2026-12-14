# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 权限码播种迁移按平台既有口径（v469）直写 permissions 表。
"""v564 —— 候选人 PII 揭示权限播种（§5.3 默认掩码 + 揭示授权）。

背景：
  `candidate.phone` / `candidate.email` 在 YAML 声明了 L3 读面掩码
  （``semantics.pii``），由 ``meta.core.pii_targets`` 派生为可揭示目标；
  对象级 ``pii.reveal_permission`` 与字段级同码，均为 ``candidate:sensitive_read``。

  v558 的 21 个招聘权限码不含揭示码，本迁移补齐，避免「派生得出、库里无码」的
  悬空权限。

口径:
  · 仅新增权限码，不授予任何角色（默认拒绝，按需授权）；
  · 幂等可重放：已存在则跳过。

回滚: 删除本迁移新增且无角色/权限集绑定的权限码。
"""

import os
import sqlite3

MIGRATION_NAME = 'v564__hcm_recruiting_pii_reveal_permission'

PERMISSIONS = (
    ('candidate:sensitive_read', '候选人 PII 揭示（手机号/邮箱）'),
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


def migrate(db_path, skip_backup=False):
    print('[v564] 候选人 PII 揭示权限')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        _do_permissions(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        if not _table_exists(conn, 'permissions'):
            return {'ok': False, 'error': 'permissions table missing'}
        checks = {}
        for code, _ in PERMISSIONS:
            exists = conn.execute(
                'SELECT 1 FROM permissions WHERE code=?', [code]).fetchone()
            checks['permission.%s' % code] = bool(exists)
        return {'ok': all(checks.values()), 'checks': checks}
    finally:
        conn.close()


def rollback(db_path):
    print('[v564 rollback] 删除无绑定的候选人揭示权限码')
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