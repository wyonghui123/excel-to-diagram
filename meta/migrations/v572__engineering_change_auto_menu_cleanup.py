# -*- coding: utf-8 -*-
"""v572 —— 工程变更单自动菜单回收（修正重复入口）。

背景同 v503 / v504：MenuAutoGenerator 只插不改，engineering_change 的
``skip_auto_menu`` 此前只写在 YAML 顶层（生成器只读 ``ui_view_config``），
于是 BO 已有手工入口 ``engineering-change``（v463 落地）时，早期自动生成的
``engineering_change-list`` 仍活跃，侧边栏出现两条入口。

本迁移：
  1. 回收 ``engineering_change-list``（is_active=0，不物理删除，可 downgrade）；
  2. 同步下线 menu_permissions 中该菜单的权限行。

配套改动：engineering_change.yaml 的 ``ui_view_config.skip_auto_menu: true``，
生成器此后不再产出该行。

不做: 不改 engineering_change.yaml 以外的对象；不动 database 结构。
幂等: 按 menu_code 置 is_active，重复执行终态一致。
"""
import sqlite3

MIGRATION_NAME = 'v572__engineering_change_auto_menu_cleanup'

MENUS_TABLE = 'menus'
MENU_PERMISSIONS_TABLE = 'menu_permissions'

#: (待回收的自动菜单, 收纳入口)
RETIREMENTS = (
    ('engineering_change-list', 'engineering-change'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _active(conn, code):
    row = conn.execute('SELECT is_active FROM menus WHERE menu_code=?',
                       (code,)).fetchone()
    return None if row is None else row[0]


def _reachable(conn, code):
    """自身活跃且祖先链全部活跃（避免收纳入口在已下线容器里）。"""
    seen = 0
    while code and seen < 6:
        row = conn.execute('SELECT parent_menu, is_active FROM menus WHERE menu_code=?',
                           (code,)).fetchone()
        if not row or row[1] != 1:
            return False
        code, seen = row[0], seen + 1
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v572] 开始: 回收工程变更单重复自动菜单')
        if not _has_table(conn, MENUS_TABLE):
            print('[v572] [SKIP] menus 表不存在')
            return True

        conn.execute('BEGIN')
        retired, skipped = [], []
        for old_code, keeper in RETIREMENTS:
            if not _reachable(conn, keeper):
                skipped.append((old_code, keeper))
                continue
            if _active(conn, old_code) != 1:
                continue
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?', (old_code,))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET is_active=0 WHERE menu_code=?',
                    (old_code,))
            retired.append(old_code)

        conn.commit()
        print('[v572] 完成: 回收 %d 条 %s' % (len(retired), ', '.join(retired)))
        if skipped:
            print('[v572] [SKIP] 收纳入口不可达，保留 %s'
                  % ', '.join('%s(%s)' % item for item in skipped))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _has_table(conn, MENUS_TABLE):
            print('[v572 verify] [SKIP] menus 表不存在')
            return True
        bad = []
        for old_code, keeper in RETIREMENTS:
            if not _reachable(conn, keeper):
                continue
            if _active(conn, old_code) == 1:
                bad.append(old_code)
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                row = conn.execute(
                    'SELECT is_active FROM menu_permissions WHERE menu_code=?',
                    (old_code,)).fetchone()
                if row and row[0] != 0:
                    bad.append(old_code + '(perm)')
        if bad:
            print('[v572 verify] FAIL: 仍活跃 %s' % ', '.join(bad))
            return False
        print('[v572 verify] OK: 工程变更单重复入口已回收')
        return True
    finally:
        conn.close()


def downgrade(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v572] 回滚: 恢复被回收的自动菜单')
        for old_code, _keeper in RETIREMENTS:
            conn.execute('UPDATE menus SET is_active=1 WHERE menu_code=?', (old_code,))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET is_active=1 WHERE menu_code=?',
                    (old_code,))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate
