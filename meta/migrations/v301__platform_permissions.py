# -*- coding: utf-8 -*-
"""v301 —— 平台级（跨租户）权限码播种。

细化方案（租户模型 P2 · platform.*）:
  · 平台级动作统一命名空间 ``platform.<域>.<动作>``，单一真源
    ``meta/core/platform_permissions.py``；
  · 本期落 ``platform.tenant.switch``：/login、/dev-login、/me 的
    ``can_switch_tenant`` 判定与 POST /api/v1/session/tenant 的授权；
  · 只播种"可授予"，不写 permission_set_permissions —— 默认仅 ``'*'``
    持有，普通租户管理员不因本迁移获得跨租户切换能力。

幂等: permissions 用 INSERT OR IGNORE；重复执行打印 SKIP 不报错。
"""
import sqlite3
from pathlib import Path

from meta.core.platform_permissions import PLATFORM_PERMISSIONS

MIGRATION_NAME = 'v301__platform_permissions'

PERMISSIONS = 'permissions'


def _has_table(conn, name) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _seed_permissions(conn) -> int:
    created = 0
    for code, name in PLATFORM_PERMISSIONS:
        resource_type, action = code.split('.', 1)
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', [code, name, resource_type, action])
        if cur.rowcount and cur.rowcount > 0:
            created += 1
    return created


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v301] SKIP: database not found: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _has_table(conn, PERMISSIONS):
            print('[v301] [SKIP] permissions 表不存在')
            return False
        created = _seed_permissions(conn)
        conn.commit()
        print('[v301] 完成: 新增平台级权限码 %d 条（幂等）' % created)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v301 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        for code, _name in PLATFORM_PERMISSIONS:
            row = conn.execute(
                'SELECT resource_type, action FROM permissions WHERE code=?',
                [code]).fetchone()
            if not row:
                print('[v301 verify] FAIL: 缺权限码 %s' % code)
                return False
            resource_type, action = code.split('.', 1)
            if row[0] != resource_type or row[1] != action:
                print('[v301 verify] FAIL: %s 的资源/动作不符: %s' % (code, row))
                return False
        print('[v301 verify] OK: %d 个平台级权限码' % len(PLATFORM_PERMISSIONS))
        return True
    finally:
        conn.close()


upgrade = migrate
