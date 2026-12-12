# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 菜单迁移按平台既有口径直写 menus / menu_permissions / permissions。
"""[B5-T9] 福利菜单与权限：福利工作台 + 参保独立菜单 + 权限码登记。

依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T9（Q5=A）
  · benefit-workbench「福利工作台」：5 个配置页签在前端页内呈现（custom_page），
    配置对象（计划 / 选项 / 资格 / 费率保额 / 窗口 / 缴费）不自动生成菜单；
  · benefit-enrollment「参保」：独立 object_list 菜单；
  · menu_permissions 绑 benefit_plan:* / benefit_enrollment:* / benefit_contribution:read；
  · 菜单树恒为 2 层（分组 → 菜单），由 meta.core.menu_layering.apply_layering 保证。

偏差: 平台 menus / menu_permissions 为全局表（无 tenant_id），不存在 tenant_menu，
      故 T9.3「每租户播一份」在本平台无落点，改由菜单权限 + 角色授权控制可见性。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

MENU_TABLE = 'menus'
MENU_PERMISSION_TABLE = 'menu_permissions'
PERMISSION_TABLE = 'permissions'
GROUP_CODE = 'hr-core'

WORKBENCH = 'benefit-workbench'
ENROLLMENT_MENU = 'benefit-enrollment'

CONFIG_OBJECTS = (
    'benefit_plan', 'benefit_plan_option', 'benefit_eligibility_profile',
    'benefit_rate', 'benefit_coverage_rule', 'benefit_enrollment_window',
)

PERMISSION_CODES: Tuple[Tuple[str, str], ...] = (
    ('benefit_plan:read', '福利计划查看'),
    ('benefit_plan:create', '福利计划新建'),
    ('benefit_plan:update', '福利计划编辑'),
    ('benefit_plan:delete', '福利计划删除'),
    ('benefit_enrollment:read', '参保记录查看'),
    ('benefit_enrollment:create', '参保记录新建'),
    ('benefit_enrollment:update', '参保记录编辑'),
    ('benefit_enrollment:submit', '参保提交'),
    ('benefit_enrollment:approve', '参保审批'),
    ('benefit_enrollment:activate', '参保生效'),
    ('benefit_enrollment:cancel', '参保取消'),
    ('benefit_enrollment:reject', '参保驳回'),
    ('benefit_enrollment:waive', '参保放弃'),
    ('benefit_contribution:read', '福利缴费查看'),
    ('benefit_contribution:void', '福利缴费冲销'),
)

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': WORKBENCH,
        'menu_name': '福利工作台',
        'menu_path': '/hr-core/benefits',
        'page_type': 'custom_page',
        'object_types': json.dumps(list(CONFIG_OBJECTS), ensure_ascii=False),
        'primary_object_type': 'benefit_plan',
        'required_permissions': json.dumps(['benefit_plan:read']),
        'icon': 'Present',
        'description': '福利配置与参保工作台（计划 / 资格 / 费率保额 / 窗口 / 参保记录）',
        'sort_order': 655,
    },
    {
        'menu_code': ENROLLMENT_MENU,
        'menu_name': '参保',
        'menu_path': '/object/benefit_enrollment',
        'page_type': 'object_list',
        'object_types': json.dumps(
            ['benefit_enrollment', 'benefit_enrollment_dependent'], ensure_ascii=False),
        'primary_object_type': 'benefit_enrollment',
        'required_permissions': json.dumps(['benefit_enrollment:read']),
        'icon': 'Tickets',
        'description': '员工福利参保记录（含家属）',
        'sort_order': 656,
    },
)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def _upsert_menu(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute('SELECT 1 FROM %s WHERE menu_code=?' % MENU_TABLE,
                          (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, object_types=?, '
            'primary_object_type=?, required_permissions=?, icon=?, description=?, '
            'sort_order=?, is_active=1, parent_menu=? WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['page_type'], row['object_types'],
             row['primary_object_type'], row['required_permissions'], row['icon'],
             row['description'], row['sort_order'], GROUP_CODE, row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, object_types, '
        'primary_object_type, required_permissions, parent_menu, icon, description, '
        'sort_order, is_active, show_in_sidebar, auto_generated) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 0)",
        (row['menu_code'], row['menu_name'], row['menu_path'], row['page_type'],
         row['object_types'], row['primary_object_type'], row['required_permissions'],
         GROUP_CODE, row['icon'], row['description'], row['sort_order']))


def _upsert_menu_permission(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute(
        'SELECT 1 FROM %s WHERE menu_code=?' % MENU_PERMISSION_TABLE,
        (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, is_active=1 '
            'WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['required_permissions'],
             GROUP_CODE, row['icon'], row['sort_order'], row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
        'required_permissions, parent_menu, icon, sort_order, is_active) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        (row['menu_code'], row['menu_name'], row['menu_path'],
         row['required_permissions'], GROUP_CODE, row['icon'], row['sort_order']))


def _upsert_permissions(conn: sqlite3.Connection) -> None:
    for code, name in PERMISSION_CODES:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            continue
        conn.execute('INSERT INTO %s (code, name) VALUES (?, ?)' % PERMISSION_TABLE,
                     (code, name))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上登记菜单 / 菜单权限 / 权限码（幂等）。"""
    for table in (MENU_TABLE, MENU_PERMISSION_TABLE, PERMISSION_TABLE):
        if not _has_table(conn, table):
            print('  - [SKIP] %s 不存在（最小夹具）' % table)
            return True
    for row in MENUS:
        _upsert_menu(conn, row)
        _upsert_menu_permission(conn, row)
    _upsert_permissions(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    # skip_backup: MigrationRunner 已统一备份
    path = Path(db_path)
    if not path.exists():
        print('[v546] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v546] 开始: 福利工作台 + 参保菜单 + 权限码')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v546] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, MENU_TABLE):
            print('[v546 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % MENU_TABLE)
            return True
        problems: List[str] = []
        for row in MENUS:
            menu = conn.execute(
                'SELECT parent_menu, is_active, show_in_sidebar FROM menus '
                'WHERE menu_code=?', (row['menu_code'],)).fetchone()
            if not menu:
                problems.append('缺菜单: %s' % row['menu_code'])
                continue
            if menu[0] != GROUP_CODE:
                problems.append('%s 父菜单应为 %s，实为 %s'
                                % (row['menu_code'], GROUP_CODE, menu[0]))
            if not menu[1]:
                problems.append('%s 未启用' % row['menu_code'])
            perm = conn.execute(
                'SELECT required_permissions FROM %s WHERE menu_code=? AND is_active=1'
                % MENU_PERMISSION_TABLE, (row['menu_code'],)).fetchone()
            if not perm:
                problems.append('缺菜单权限: %s' % row['menu_code'])
            elif not json.loads(perm[0] or '[]'):
                problems.append('%s 未绑定权限' % row['menu_code'])

        if _has_table(conn, MENU_PERMISSION_TABLE):
            orphans = [row[0] for row in conn.execute(
                'SELECT menu_code FROM %s WHERE menu_code NOT IN '
                '(SELECT menu_code FROM menus)' % MENU_PERMISSION_TABLE)]
            if orphans:
                problems.append('孤儿菜单权限: %s' % ', '.join(orphans))

        if _has_table(conn, PERMISSION_TABLE):
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s' % PERMISSION_TABLE)}
            missing = [code for code, _name in PERMISSION_CODES if code not in codes]
            if missing:
                problems.append('缺权限码: %s' % ', '.join(missing))

        placeholders = ', '.join('?' for _ in CONFIG_OBJECTS)
        auto = [row[0] for row in conn.execute(
            'SELECT menu_code FROM menus WHERE primary_object_type IN (%s) '
            'AND menu_code NOT IN (?, ?)' % placeholders,
            CONFIG_OBJECTS + (WORKBENCH, ENROLLMENT_MENU))]
        if auto:
            problems.append('配置对象出现菜单行: %s' % ', '.join(auto))

        if problems:
            print('[v546 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v546 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v546 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v546 rollback] 撤销福利菜单与权限码')
        conn.execute('BEGIN IMMEDIATE')
        codes = [row['menu_code'] for row in MENUS]
        placeholders = ', '.join('?' for _ in codes)
        if _has_table(conn, MENU_PERMISSION_TABLE):
            conn.execute('DELETE FROM %s WHERE menu_code IN (%s)'
                         % (MENU_PERMISSION_TABLE, placeholders), codes)
        if _has_table(conn, MENU_TABLE):
            conn.execute('DELETE FROM menus WHERE menu_code IN (%s)' % placeholders, codes)
        if _has_table(conn, PERMISSION_TABLE):
            for code, _name in PERMISSION_CODES:
                conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE, (code,))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()