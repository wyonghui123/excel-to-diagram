# -*- coding: utf-8 -*-
"""[v407 2026-11-29] 供应商待开票台账：权限码 + 菜单

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §5 / §7

范围:
  1. 新增权限码 supplier_uninvoiced:read（自定义只读端点，无 BO 绑定）
  2. 新增 custom_page 菜单 supplier-uninvoiced-ledger（静态路由
     /purchase/supplier-uninvoiced-ledger 在 src/router 注册）
  3. admin 权限集授权；menu_permissions 兼容表同步
  4. 菜单由 migration 维护 ⇒ 必须登记到
     meta/scripts/init_menu_permissions.py 的 MIGRATION_OWNED_MENUS，
     否则每次启动会被当成 stale 物理删除（v225 事故）。

回滚:
  菜单退役（is_active=0）+ 删除 menu_permissions / 授权行；不物理删菜单，
  不删权限码（避免历史授权审计断链）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v407__supplier_uninvoiced_ledger_menu'

PERMISSIONS = (
    ('supplier_uninvoiced:read', '供应商待开票台账查看',
     'supplier_uninvoiced', 'read'),
)

GRANT_TO_SETS = ('admin',)

MENU = {
    'menu_code': 'supplier-uninvoiced-ledger',
    'menu_name': '供应商待开票台账',
    'menu_path': '/purchase/supplier-uninvoiced-ledger',
    'parent_menu': 'procurement',
    'icon': 'Tickets',
    'color': '#8b5cf6',
    'sort_order': 90,
    'description': '按订单 / 收货 / 寄售三桶展示未开票余量（视图为唯一算术真源）',
    'required_permissions': ['supplier_uninvoiced:read'],
}

DATA_PERMISSION_HINT = {
    'resource_types': [],
    'message': '台账为只读派生视图，数据权限随供应商档案继承',
}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - permissions 表不存在, 跳过权限写入')
        return
    created = 0
    for code, name, resource_type, action in PERMISSIONS:
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        if cur.rowcount:
            created += 1
            print('  - [NEW] 权限 %s' % code)
    print('  - [SUMMARY] permissions: +%s' % created)


def _do_grants(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'permissions')
            and _table_exists(conn, 'permission_sets')
            and _table_exists(conn, 'permission_set_permissions')):
        print('  - 权限集相关表缺失, 跳过授权')
        return
    cols = {row[1] for row in
            conn.execute('PRAGMA table_info(permission_set_permissions)')}
    id_col = ('permission_set_id' if 'permission_set_id' in cols
              else 'role_id' if 'role_id' in cols else '')
    if not id_col:
        return
    has_code_col = 'permission_code' in cols
    granted = 0
    for set_code in GRANT_TO_SETS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code=? AND is_active=1',
            (set_code,)).fetchone()
        if not row:
            print('  - [WARN] 权限集 %s 不存在, 跳过授权' % set_code)
            continue
        set_id = row[0]
        for code, _name, _rtype, _action in PERMISSIONS:
            prow = conn.execute(
                'SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
            if not prow:
                continue
            if conn.execute(
                    'SELECT 1 FROM permission_set_permissions WHERE %s=? '
                    'AND permission_id=?' % id_col,
                    (set_id, prow[0])).fetchone():
                continue
            if has_code_col:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_code, permission_id, granted, created_at) '
                    "VALUES (?, ?, ?, 1, datetime('now'))" % id_col,
                    (set_id, code, prow[0]))
            else:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_id, granted, created_at) '
                    "VALUES (?, ?, 1, datetime('now'))" % id_col,
                    (set_id, prow[0]))
            granted += 1
    print('  - [SUMMARY] permission_set_permissions: +%s' % granted)


def _resolve_parent(conn: sqlite3.Connection, preferred: str) -> str:
    if conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                    (preferred,)).fetchone():
        return preferred
    print('  - [WARN] 父菜单 %s 不存在，菜单挂顶层' % preferred)
    return ''


def _upsert_menu(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'menus'):
        print('  - menus 表不存在, 跳过菜单写入')
        return
    parent = _resolve_parent(conn, MENU['parent_menu'])
    required = json.dumps(MENU['required_permissions'], ensure_ascii=False)
    existing = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (MENU['menu_code'],)).fetchone()
    if existing:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, '
            "object_types='[]', primary_object_type=NULL, bo_bindings='[]', "
            'required_permissions=?, parent_menu=?, icon=?, color=?, '
            'description=?, sort_order=?, is_active=1, show_in_sidebar=1 '
            'WHERE menu_code=?',
            (MENU['menu_name'], MENU['menu_path'], 'custom_page', required,
             parent, MENU['icon'], MENU['color'], MENU['description'],
             MENU['sort_order'], MENU['menu_code']))
        print('  - [UPDATE] 菜单 %s' % MENU['menu_code'])
    else:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, bo_bindings, "
            "required_permissions, parent_menu, icon, color, description, "
            "sort_order, is_active, show_in_sidebar, auto_generated) "
            "VALUES (?, ?, ?, 'custom_page', '[]', NULL, '[]', ?, ?, ?, ?, ?, "
            "?, 1, 1, 0)",
            (MENU['menu_code'], MENU['menu_name'], MENU['menu_path'], required,
             parent, MENU['icon'], MENU['color'], MENU['description'],
             MENU['sort_order']))
        print('  - [NEW] 菜单 %s (%s)' % (MENU['menu_code'], MENU['menu_name']))

    if _table_exists(conn, 'menu_permissions'):
        row = conn.execute(
            'SELECT 1 FROM menu_permissions WHERE menu_code=?',
            (MENU['menu_code'],)).fetchone()
        hint = json.dumps(DATA_PERMISSION_HINT, ensure_ascii=False)
        if row:
            conn.execute(
                'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
                'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
                'is_active=1, data_permission_hint=? WHERE menu_code=?',
                (MENU['menu_name'], MENU['menu_path'], required, parent,
                 MENU['icon'], MENU['sort_order'], hint, MENU['menu_code']))
        else:
            conn.execute(
                'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
                'required_permissions, required_any_permission, parent_menu, '
                'icon, sort_order, is_active, data_permission_hint) '
                'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
                (MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
                 required, parent, MENU['icon'], MENU['sort_order'], hint))
        print('  - [SYNC] menu_permissions: %s' % MENU['menu_code'])


def migrate_conn(conn) -> bool:
    _do_permissions(conn)
    _do_grants(conn)
    _upsert_menu(conn)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v407] 开始: 供应商待开票台账 权限 + 菜单')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'permissions'):
        print('[v407] FAIL: permissions 表不存在')
        return False
    for code, _name, _rtype, _action in PERMISSIONS:
        if not conn.execute('SELECT 1 FROM permissions WHERE code=?',
                            (code,)).fetchone():
            print('[v407] FAIL: 缺权限 %s' % code)
            return False
    row = conn.execute(
        'SELECT page_type, is_active, show_in_sidebar, required_permissions '
        'FROM menus WHERE menu_code=?', (MENU['menu_code'],)).fetchone()
    if not row:
        print('[v407] FAIL: 缺菜单 %s' % MENU['menu_code'])
        return False
    if row[0] != 'custom_page' or not row[1] or not row[2]:
        print('[v407] FAIL: 菜单属性不符: %s' % (row,))
        return False
    if 'supplier_uninvoiced:read' not in (row[3] or ''):
        print('[v407] FAIL: 菜单权限门槛缺失')
        return False
    print('[v407] PASS: 权限 + 菜单就绪')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v407] FAIL: DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        if _table_exists(conn, 'menus'):
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                         (MENU['menu_code'],))
        if _table_exists(conn, 'menu_permissions'):
            conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                         (MENU['menu_code'],))
        if _table_exists(conn, 'permission_set_permissions'):
            for code, _name, _rtype, _action in PERMISSIONS:
                prow = conn.execute(
                    'SELECT id FROM permissions WHERE code=?',
                    (code,)).fetchone()
                if prow:
                    conn.execute(
                        'DELETE FROM permission_set_permissions '
                        'WHERE permission_id=?', (prow[0],))
        conn.commit()
        print('[v407] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v407] 回滚失败: %s' % exc)
        return False


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v407] 开始回滚: 菜单退役')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback