# -*- coding: utf-8 -*-
"""v509 —— HCM 灰名单菜单上架。

背景：
  v501 为 5 个 BO 建了显式菜单（menu_code='<object_id>-list'），但当时这些 BO
  缺 ui_view_config，菜单与菜单权限被置 is_active=0（见 v501 DEACTIVATED_MENUS）。
  同批次已补齐三态 ui_view_config（list/form/detail）并声明 skip_auto_menu: true，
  菜单唯一由 v501 拥有，故本迁移只做「上架」，不新建、不改结构。

逻辑：
  · menus / menu_permissions 表存在时，按 menu_code 把 is_active 置 1；
  · 表不存在则跳过（空库/裁剪库不报错）；
  · 菜单行不存在时不新建（迁移归属 v501，避免双写）。

幂等: 纯 UPDATE 恒等式，重复执行为 no-op。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v509__hcm_gray_menu_activation'

MENU_CODES = (
    'external_worker-list',
    'external_worker_invoice-list',
    'qualification_def-list',
    'qualification_holding-list',
    'person_skill-list',
)


def _has_table(conn, name):
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _activate(conn, table):
    activated = 0
    for code in MENU_CODES:
        cur = conn.execute(
            'UPDATE %s SET is_active=1 WHERE menu_code=?' % table, [code])
        activated += cur.rowcount or 0
    return activated


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v509] 开始: HCM 灰名单菜单上架')
        conn.execute('BEGIN')
        total = 0
        for table in ('menus', 'menu_permissions'):
            if not _has_table(conn, table):
                print('[v509] [SKIP] %s 表不存在，跳过上架' % table)
                continue
            count = _activate(conn, table)
            print('[v509] %s 上架 %d 条' % (table, count))
            total += count
        conn.commit()
        print('[v509] 完成: 上架 %d 行（5 个菜单 x 2 张表，候选 %d 行）'
              % (total, len(MENU_CODES) * 2))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def migrate_conn(conn):
    total = 0
    for table in ('menus', 'menu_permissions'):
        if not _has_table(conn, table):
            print('[v509] [SKIP] %s 表不存在，跳过上架' % table)
            continue
        count = _activate(conn, table)
        print('[v509] %s 上架 %d 条' % (table, count))
        total += count
    print('[v509] 完成: 上架 %d 行（5 个菜单 x 2 张表，候选 %d 行）'
          % (total, len(MENU_CODES) * 2))
    return True


def verify_conn(conn) -> bool:
    if not _has_table(conn, 'menus'):
        print('[v509 verify] [SKIP] menus 表不存在')
        return True
    rows = {row[0]: row[1] for row in conn.execute(
        'SELECT menu_code, is_active FROM menus WHERE menu_code IN (%s)'
        % ', '.join('?' for _ in MENU_CODES), list(MENU_CODES))}
    missing = [code for code in MENU_CODES if code not in rows]
    offline = [code for code in MENU_CODES
               if code in rows and rows[code] != 1]
    if missing or offline:
        if missing:
            print('[v509 verify] FAIL: 菜单缺失 %d 条: %s'
                  % (len(missing), ', '.join(missing)))
        if offline:
            print('[v509 verify] FAIL: 菜单未上架 %d 条: %s'
                  % (len(offline), ', '.join(offline)))
        return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v509 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()