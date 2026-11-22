# -*- coding: utf-8 -*-
"""v354 —— 播种客户寄售菜单的 read 权限码。

背景:
  platform_check --seeds 报两个菜单入口权限码在库中不存在：
  ``customer_consignment_site:read`` 与 ``customer_consignment_consumption:read``。
  两者已声明于各自 YAML 的 ``seeds.permissions``，但存量库未播种 ⇒ 菜单不可见、
  strict 模式下必然 403。

范围（2 条）:
  · customer_consignment_site:read
  · customer_consignment_consumption:read

幂等: INSERT OR IGNORE，重复执行为 no-op；permissions 表不存在时跳过。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v354__consignment_menu_read_permissions'

PERMISSIONS = 'permissions'

SEED = (
    ('customer_consignment_site:read', '客户寄售站点查看'),
    ('customer_consignment_consumption:read', '客户寄售消耗确认查看'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v354] SKIP: database not found: %s' % path)
        return True
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v354] 开始: 播种客户寄售菜单 read 权限码')
        if not _has_table(conn, PERMISSIONS):
            print('[v354] [SKIP] permissions 表不存在')
            return True
        conn.execute('BEGIN')
        created = 0
        for code, name in SEED:
            resource_type, action = code.split(':', 1)
            cur = conn.execute(
                'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
                'VALUES (?, ?, ?, ?)', [code, name, resource_type, action])
            if cur.rowcount and cur.rowcount > 0:
                created += 1
        conn.commit()
        print('[v354] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        if not created:
            print('[v354] [SKIP] 全部已存在')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v354 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _has_table(conn, PERMISSIONS):
            print('[v354 verify] FAIL: permissions 表不存在')
            return False
        existing = {row[0] for row in conn.execute('SELECT code FROM %s' % PERMISSIONS)}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v354 verify] FAIL: 缺失 %d 条: %s' % (len(missing), ', '.join(missing)))
            return False
        return True
    finally:
        conn.close()
