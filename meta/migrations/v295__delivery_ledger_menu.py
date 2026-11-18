# -*- coding: utf-8 -*-
"""[v295 2026-11-19] 统一交付台账菜单（阶段一）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §8.1

内容:
  1. 新增只读菜单 delivery-ledger（page_type=object_list），
     主对象 = delivery_ledger（视图元模型，见 meta/schemas/delivery_ledger.yaml）。
  2. 权限码复用视图动作 `delivery_ledger:read`；meta 自动种子里若尚未生成，
     本迁移补插一行（幂等 INSERT OR IGNORE），避免菜单因缺权限不可见。
  3. 同步 menu_permissions（旧权限表兼容）。

回滚:
  DELETE 菜单与 menu_permissions 行；不删权限码（由元模型自动维护）。

[ALLOW_DESTRUCTIVE] rollback 仅删除本次新增的菜单行。
"""
from __future__ import annotations

import json
import os
import sqlite3

MIGRATION_NAME = 'v295__delivery_ledger_menu'

PARENT_MENU_CODE = 'procurement'
PERMISSION_CODE = 'delivery_ledger:read'

MENU = {
    'menu_code': 'delivery-ledger',
    'menu_name': '交付台账',
    'menu_path': '/delivery-ledger',
    'page_type': 'object_list',
    'primary_object_type': 'delivery_ledger',
    'object_types': ['delivery_ledger'],
    'bo_bindings': [
        {'bo_id': 'delivery_ledger', 'role': 'primary',
         'include_actions': ['read', 'list']},
    ],
    'required_permissions': [PERMISSION_CODE],
    'parent_menu': PARENT_MENU_CODE,
    'icon': 'Van',
    'color': '#0ea5e9',
    'description': '出站交货 / 入站收货 / 内部调拨三方向统一只读台账',
    'sort_order': 5,
    'show_in_sidebar': 1,
    'data_permission_hint': {
        'resource_types': ['delivery_ledger'],
        'message': '建议按库存组织分配交付台账数据权限',
    },
}


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _insert_permission(conn):
    if not _table_exists(conn, 'permissions'):
        print('  - permissions 表不存在，跳过')
        return
    conn.execute(
        "INSERT OR IGNORE INTO permissions (code, name, resource_type, action, scope) "
        "VALUES (?, ?, ?, ?, 'all')",
        (PERMISSION_CODE, '交付台账read', 'delivery_ledger', 'read'))
    print('  - [SYNC] permission: %s' % PERMISSION_CODE)


def _insert_menu(conn):
    if not _table_exists(conn, 'menus'):
        print('  - menus 表不存在，跳过')
        return
    if conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                    (MENU['menu_code'],)).fetchone():
        print("  - [SKIP] 菜单 %s 已存在" % MENU['menu_code'])
        conn.execute(
            "UPDATE menus SET show_in_sidebar=1, is_active=1 WHERE menu_code=?",
            (MENU['menu_code'],))
    else:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, bo_bindings, "
            "required_permissions, parent_menu, icon, color, description, "
            "sort_order, is_active, show_in_sidebar, auto_generated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0)",
            (
                MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
                MENU['page_type'],
                json.dumps(MENU['object_types'], ensure_ascii=False),
                MENU['primary_object_type'],
                json.dumps(MENU['bo_bindings'], ensure_ascii=False),
                json.dumps(MENU['required_permissions'], ensure_ascii=False),
                MENU['parent_menu'], MENU['icon'], MENU['color'],
                MENU['description'], MENU['sort_order'],
                MENU['show_in_sidebar'],
            ),
        )
        print("  - [NEW] 菜单 %s (%s)" % (MENU['menu_code'], MENU['menu_name']))

    if _table_exists(conn, 'menu_permissions'):
        conn.execute(
            "INSERT OR IGNORE INTO menu_permissions (menu_code, menu_name, "
            "menu_path, required_permissions, required_any_permission, "
            "parent_menu, icon, sort_order, is_active, data_permission_hint) "
            "VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)",
            (
                MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
                json.dumps(MENU['required_permissions'], ensure_ascii=False),
                MENU['parent_menu'], MENU['icon'], MENU['sort_order'],
                json.dumps(MENU['data_permission_hint'], ensure_ascii=False),
            ),
        )
        print("  - [SYNC] menu_permissions: %s" % MENU['menu_code'])


def _do_upgrade(conn):
    _insert_permission(conn)
    _insert_menu(conn)
    return True


def migrate(db_path, skip_backup=False):
    print('[v295] 交付台账菜单')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        _do_upgrade(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(db_path):
        print('  - [FAIL] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            'SELECT page_type, primary_object_type FROM menus '
            'WHERE menu_code=?', (MENU['menu_code'],)).fetchone()
        if not row:
            print('  - [FAIL] 菜单缺失')
            return False
        if row[0] != 'object_list' or row[1] != 'delivery_ledger':
            print('  - [FAIL] 菜单属性不符: %s' % (row,))
            return False
        perm = conn.execute(
            'SELECT 1 FROM permissions WHERE code=?', (PERMISSION_CODE,)).fetchone()
        if not perm:
            print('  - [FAIL] 权限码缺失: %s' % PERMISSION_CODE)
            return False
        print('  - [OK] menu=%s page_type=%s primary=%s permission=%s'
              % (MENU['menu_code'], row[0], row[1], PERMISSION_CODE))
        return True
    finally:
        conn.close()


def rollback(db_path):
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                     (MENU['menu_code'],))
        conn.execute('DELETE FROM menus WHERE menu_code=?', (MENU['menu_code'],))
        conn.commit()
        print('  - [ROLLBACK] 菜单已删除: %s' % MENU['menu_code'])
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target)
    verify(target)
