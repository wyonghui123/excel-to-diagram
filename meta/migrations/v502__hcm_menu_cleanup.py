# -*- coding: utf-8 -*-
"""v502 —— HCM 菜单残留清理：回收员工排班的历史自动菜单。

背景:
  employee_shift_assignment 的 BO 已声明 ui_view_config.skip_auto_menu: true，
  但库里仍保留早期由 MenuAutoGenerator 生成的 employee_shift_assignment-list
  （auto_generated=1）。v501 分层归位后它挂在「人事管理」下，与
  att-schedule-list（排班）语义重复，且指向未配置三态的通用列表页。

做法（与 v501 及 meta-menu-retirement 规范一致）:
  is_active=0，保留行；menus 与 menu_permissions 同步下线，可 downgrade 复原。
  不物理删除 —— 物理删除会连带丢失排序/层级信息，且不可幂等重放。

不做:
  · 不动 employee-list 的 menu_path=/master-data/employee
    （v185 / e2e / 迁移测试均引用该路径）
  · 其它域的同类"BO 已 skip_auto_menu 但残留自动菜单"（销售/采购/BOM 等 120+ 条）
    不在本迁移范围

幂等: 仅按 menu_code 置 is_active，重复执行终态一致。
"""
import sqlite3

MIGRATION_NAME = 'v502__hcm_menu_cleanup'

MENUS_TABLE = 'menus'
MENU_PERMISSIONS_TABLE = 'menu_permissions'

#: 收纳入口：排班（下线后用户经此入口排班）
KEEP_MENU = 'att-schedule-list'

#: 待回收的历史自动菜单
RETIRED_MENUS = ('employee_shift_assignment-list',)

#: 排序校正：员工是 hr-core 的主体实体，须排在岗位/职族/职级之前。
#: 声明真源在 meta/scripts/init_menu_permissions.SYSTEM_MENUS（同版本改为 10），
#: 这里同步存量库，避免必须等下一次启动才生效。第三列为回滚值。
REORDER_MENUS = (('employee-list', 10, 102),)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def migrate_conn(conn):
    print('[v502] 开始: HCM 菜单残留清理（员工排班自动菜单）')
    if not _has_table(conn, MENUS_TABLE):
        print('[v502] [SKIP] menus 表不存在')
        return True

    conn.execute('BEGIN')
    try:
        row = conn.execute(
            'SELECT is_active FROM menus WHERE menu_code=?', (KEEP_MENU,)).fetchone()
        if not row or row[0] != 1:
            # 收纳入口不可用则下线会让功能无处可达
            conn.rollback()
            print('[v502] [SKIP] 收纳入口 %s 未启用，放弃下线' % KEEP_MENU)
            return False

        offline = 0
        for code in RETIRED_MENUS:
            cur = conn.execute(
                'UPDATE menus SET is_active=0 WHERE menu_code=?', (code,))
            offline += cur.rowcount or 0
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET is_active=0 WHERE menu_code=?', (code,))

        for code, sort_order, _old in REORDER_MENUS:
            conn.execute('UPDATE menus SET sort_order=? WHERE menu_code=?',
                         (sort_order, code))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET sort_order=? WHERE menu_code=?',
                    (sort_order, code))

        conn.commit()
        print('[v502] 完成: 下线自动菜单 %d 条 %s；排序校正 %s'
              % (offline, ', '.join(RETIRED_MENUS),
                 ', '.join('%s→%d' % (code, sort_order)
                           for code, sort_order, _old in REORDER_MENUS)))
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, MENUS_TABLE):
        print('[v502 verify] [SKIP] menus 表不存在')
        return True
    row = conn.execute(
        'SELECT is_active FROM menus WHERE menu_code=?', (KEEP_MENU,)).fetchone()
    if not row or row[0] != 1:
        print('[v502 verify] FAIL: 收纳入口 %s 未启用' % KEEP_MENU)
        return False
    for code in RETIRED_MENUS:
        row = conn.execute(
            'SELECT is_active FROM menus WHERE menu_code=?', (code,)).fetchone()
        # 行不存在（干净库）视为已回收
        if row and row[0] != 0:
            print('[v502 verify] FAIL: %s is_active=%s，期望 0' % (code, row[0]))
            return False
        if _has_table(conn, MENU_PERMISSIONS_TABLE):
            perm = conn.execute(
                'SELECT is_active FROM menu_permissions WHERE menu_code=?',
                (code,)).fetchone()
            if perm and perm[0] != 0:
                print('[v502 verify] FAIL: %s 权限行 is_active=%s，期望 0'
                      % (code, perm[0]))
                return False
    for code, sort_order, _old in REORDER_MENUS:
        row = conn.execute(
            'SELECT sort_order FROM menus WHERE menu_code=?', (code,)).fetchone()
        if row and row[0] != sort_order:
            print('[v502 verify] FAIL: %s sort_order=%s，期望 %d'
                  % (code, row[0], sort_order))
            return False
    print('[v502 verify] OK: %s 已下线，收纳入口 %s 可用'
          % (', '.join(RETIRED_MENUS), KEEP_MENU))
    return True


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def downgrade_conn(conn):
    print('[v502] 回滚: 恢复被下线菜单')
    conn.execute('BEGIN')
    try:
        for code in RETIRED_MENUS:
            conn.execute('UPDATE menus SET is_active=1 WHERE menu_code=?', (code,))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET is_active=1 WHERE menu_code=?', (code,))
        for code, _new, old in REORDER_MENUS:
            conn.execute('UPDATE menus SET sort_order=? WHERE menu_code=?',
                         (old, code))
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                conn.execute(
                    'UPDATE menu_permissions SET sort_order=? WHERE menu_code=?',
                    (old, code))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def downgrade(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return downgrade_conn(conn)
    finally:
        conn.close()


upgrade = migrate