# -*- coding: utf-8 -*-
"""v433 - 返利三张报表菜单（P9 元数据驱动报表页）

依据:
  docs/superpowers/specs/2026-12-02-rebate-domain-spec.md v0.7 FR-013
  docs/specs/p9-meta-report-page/spec.md（report 页型 + ui_view_config.report）

动作:
  1. 新增 3 个 page_type=report 菜单（挂在返利父菜单 rebate 下）：
     · rebate-volume-report    ← rebate_volume_snapshot.yaml  ui_view_config.report
     · rebate-accrual-report   ← rebate_accrual.yaml          ui_view_config.report
     · rebate-settlement-report← rebate_settlement.yaml       ui_view_config.report
  2. 权限复用 v432 已建读权限，不新增权限码。
  3. 同步 menu_permissions（旧权限表兼容），已存在则跳过。

注: 菜单由 migration 维护 ⇒ 已登记 meta/scripts/init_menu_permissions.py
    的 MIGRATION_OWNED_MENUS，否则启动时会被当 stale 物理删除。

回滚:
  DELETE 菜单与 menu_permissions 行；不涉及业务数据、不删权限码。

[ALLOW_DESTRUCTIVE] rollback 仅删除本次新增的菜单行。
"""
from __future__ import annotations

import json
import os
import sqlite3

MIGRATION_NAME = 'v433__rebate_report_menus'

PARENT_MENU_CODE = 'rebate'

MENUS = (
    {
        'menu_code': 'rebate-volume-report',
        'menu_name': '返利业务量报表',
        'menu_path': '/rebate-volume-report',
        'page_type': 'report',
        'primary_object_type': 'rebate_volume_snapshot',
        'object_types': ['rebate_volume_snapshot'],
        'bo_bindings': [
            {'bo_id': 'rebate_volume_snapshot', 'role': 'primary',
             'include_actions': ['read', 'list']},
        ],
        'required_permissions': [
            'rebate_volume_snapshot:read', 'rebate_contract:read'],
        'icon': 'TrendCharts',
        'color': '#f59e0b',
        'description': '按商品汇总合同期间内的返利取数业务量',
        'sort_order': 6,
        'data_permission_hint': {
            'resource_types': ['rebate_volume_snapshot'],
            'message': '建议按返利合同分配业务量报表数据权限',
        },
    },
    {
        'menu_code': 'rebate-accrual-report',
        'menu_name': '返利应计报表',
        'menu_path': '/rebate-accrual-report',
        'page_type': 'report',
        'primary_object_type': 'rebate_accrual',
        'object_types': ['rebate_accrual'],
        'bo_bindings': [
            {'bo_id': 'rebate_accrual', 'role': 'primary',
             'include_actions': ['read', 'list']},
        ],
        'required_permissions': ['rebate_accrual:read'],
        'icon': 'Money',
        'color': '#f59e0b',
        'description': '按期间查看应计台账与滚动余额',
        'sort_order': 7,
        'data_permission_hint': {
            'resource_types': ['rebate_accrual'],
            'message': '建议按返利合同分配应计报表数据权限',
        },
    },
    {
        'menu_code': 'rebate-settlement-report',
        'menu_name': '返利结算报表',
        'menu_path': '/rebate-settlement-report',
        'page_type': 'report',
        'primary_object_type': 'rebate_settlement',
        'object_types': ['rebate_settlement'],
        'bo_bindings': [
            {'bo_id': 'rebate_settlement', 'role': 'primary',
             'include_actions': ['read', 'list']},
        ],
        'required_permissions': ['rebate_settlement:read'],
        'icon': 'DataLine',
        'color': '#f59e0b',
        'description': '按合同与状态查看结算单金额与执行状态',
        'sort_order': 8,
        'data_permission_hint': {
            'resource_types': ['rebate_settlement'],
            'message': '建议按返利合同分配结算报表数据权限',
        },
    },
)


def _table_exists(conn, name):
    from meta.migrations import _migration_schema as _ms
    return _ms.has_table(conn, name)


def _insert_menu(conn, menu):
    if conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                    (menu['menu_code'],)).fetchone():
        print("  - [SKIP] 菜单 %s 已存在" % menu['menu_code'])
        # 幂等修正：报表页必须进侧边栏，否则 /menu-permission/visible 不下发、前端无路由
        conn.execute(
            "UPDATE menus SET show_in_sidebar=1, is_active=1 WHERE menu_code=?",
            (menu['menu_code'],))
    else:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, bo_bindings, "
            "required_permissions, parent_menu, icon, color, description, "
            "sort_order, is_active, show_in_sidebar, auto_generated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0)",
            (
                menu['menu_code'], menu['menu_name'], menu['menu_path'],
                menu['page_type'],
                json.dumps(menu['object_types'], ensure_ascii=False),
                menu['primary_object_type'],
                json.dumps(menu['bo_bindings'], ensure_ascii=False),
                json.dumps(menu['required_permissions'], ensure_ascii=False),
                PARENT_MENU_CODE, menu['icon'], menu['color'],
                menu['description'], menu['sort_order'], 1,
            ),
        )
        print("  - [NEW] 菜单 %s (%s)" % (menu['menu_code'], menu['menu_name']))

    if _table_exists(conn, 'menu_permissions'):
        conn.execute(
            "INSERT OR IGNORE INTO menu_permissions (menu_code, menu_name, "
            "menu_path, required_permissions, required_any_permission, "
            "parent_menu, icon, sort_order, is_active, data_permission_hint) "
            "VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)",
            (
                menu['menu_code'], menu['menu_name'], menu['menu_path'],
                json.dumps(menu['required_permissions'], ensure_ascii=False),
                PARENT_MENU_CODE, menu['icon'], menu['sort_order'],
                json.dumps(menu['data_permission_hint'], ensure_ascii=False),
            ),
        )
        print("  - [SYNC] menu_permissions: %s" % menu['menu_code'])


def _do_upgrade(conn):
    if not _table_exists(conn, 'menus'):
        print('  - menus 表不存在，跳过')
        return False
    for menu in MENUS:
        _insert_menu(conn, menu)
    return True


def migrate_conn(conn, skip_backup=False):
    print('[v433] 返利三张报表菜单')
    try:
        _do_upgrade(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    if not os.path.exists(db_path):
        print('[v433] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        return migrate_conn(conn, skip_backup=skip_backup)
    finally:
        conn.close()


def verify_conn(conn):
    ok = True
    for menu in MENUS:
        row = conn.execute(
            'SELECT page_type, primary_object_type, parent_menu, show_in_sidebar '
            'FROM menus WHERE menu_code=?', (menu['menu_code'],)).fetchone()
        if not row:
            print('  - [FAIL] 菜单缺失: %s' % menu['menu_code'])
            ok = False
            continue
        if (row[0] != 'report' or row[1] != menu['primary_object_type']
                or row[2] != PARENT_MENU_CODE or row[3] != 1):
            print('  - [FAIL] 菜单属性不符: %s -> %s'
                  % (menu['menu_code'], row))
            ok = False
            continue
        print('  - [OK] menu=%s page_type=%s primary=%s'
              % (menu['menu_code'], row[0], row[1]))
    return ok


def verify(db_path):
    if not os.path.exists(db_path):
        print('  - [FAIL] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()