# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐设备校准权限 / 默认权限集授权 / 质量菜单（零 DDL）。
"""v644 — 设备校准主数据权限与菜单种子（P2-4a）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.2
范围（零 DDL，数据行对齐，可重复执行）:
  1. 新增 4 条显式权限（显式质量权限 12→16）：
     · quality_calibration:read / quality_calibration:manage（校准记录）
     · quality_calibration_spec:read / quality_calibration_spec:manage（校准规格）
     框架自动派生 CRUD equipment_calibration:* / equipment_calibration_spec:* 仅平台派生，
     不进权限集、不被菜单引用；
  2. 默认权限集对齐：
     · 查看者 + quality_calibration:read、quality_calibration_spec:read
     · 编辑者 + 上述 2 read + quality_calibration:manage、quality_calibration_spec:manage
  3. 幂等 upsert 2 条质量菜单（挂 quality-management 下，show_in_sidebar=1）：
     · quality-equipment-calibrations（/quality/equipment-calibrations）
     · quality-equipment-calibration-specs（/quality/equipment-calibration-specs）
     required_permissions 分别用 quality_calibration:read / quality_calibration_spec:read。

回滚（rollback）：删除 2 条菜单、默认集新增授权与 4 条权限行。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

VIEWER_SET_NAME = '查看者'
EDITOR_SET_NAME = '编辑者'
PARENT_MENU = 'quality-management'

#: 显式质量权限（v644 新增 4 码）
PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ('quality_calibration:read', '设备校准记录查看'),
    ('quality_calibration:manage', '设备校准记录维护'),
    ('quality_calibration_spec:read', '设备校准规格查看'),
    ('quality_calibration_spec:manage', '设备校准规格维护'),
)

CALIBRATION_PERMISSIONS: Tuple[str, ...] = (
    'quality_calibration:read', 'quality_calibration:manage',
)
CALIBRATION_SPEC_PERMISSIONS: Tuple[str, ...] = (
    'quality_calibration_spec:read', 'quality_calibration_spec:manage',
)

VIEWER_GRANTS: Tuple[str, ...] = (
    'quality_calibration:read',
    'quality_calibration_spec:read',
)

EDITOR_GRANTS: Tuple[str, ...] = (
    'quality_calibration:read',
    'quality_calibration:manage',
    'quality_calibration_spec:read',
    'quality_calibration_spec:manage',
)

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'quality-equipment-calibrations',
        'menu_name': '设备校准记录',
        'menu_path': '/quality/equipment-calibrations',
        'primary_object_type': 'equipment_calibration',
        'object_types': ['equipment_calibration'],
        'required_permissions': ['quality_calibration:read'],
        'icon': 'Wrench',
        'sort_order': 83,
        'description': '设备/仪器校准记录与到期管理',
    },
    {
        'menu_code': 'quality-equipment-calibration-specs',
        'menu_name': '校准规格',
        'menu_path': '/quality/equipment-calibration-specs',
        'primary_object_type': 'equipment_calibration_spec',
        'object_types': ['equipment_calibration_spec'],
        'required_permissions': ['quality_calibration_spec:read'],
        'icon': 'Tickets',
        'sort_order': 84,
        'description': '设备/仪器校准规格与周期主数据',
    },
)

_REQUIRED_TABLES = (
    'permissions', 'permission_sets', 'permission_set_permissions', 'menus',
)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py',
            'v635__quality_metadata_alignment.py',
            'v643__quality_calibration_tables.py']


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _table_exists(conn, table: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(table))
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _rows(conn, sql: str, params: Sequence[Any] = ()) -> List[tuple]:
    cur = conn.execute(sql, tuple(params))
    return list(cur.fetchall() or [])


def _one(conn, sql: str, params: Sequence[Any] = ()) -> Optional[tuple]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _set_id(conn, name: str) -> Optional[int]:
    row = _one(conn,
               'SELECT id FROM permission_sets WHERE name=? '
               'AND is_active=1 ORDER BY id LIMIT 1', (name,))
    return int(row[0]) if row else None


def _grant(conn, set_id: int, permission_id: int) -> None:
    row = _one(conn,
               'SELECT id, granted FROM permission_set_permissions '
               'WHERE permission_set_id=? AND permission_id=? ORDER BY id LIMIT 1',
               (set_id, permission_id))
    if row is None:
        conn.execute(
            'INSERT INTO permission_set_permissions '
            '(permission_set_id, permission_id, granted, created_at) '
            'VALUES (?, ?, 1, ?)', (set_id, permission_id, _now()))
    elif int(row[1] or 0) != 1:
        conn.execute(
            'UPDATE permission_set_permissions SET granted=1 WHERE id=?',
            (int(row[0]),))


def _menu_payload(menu: Dict[str, Any]) -> Dict[str, Any]:
    primary = menu['primary_object_type']
    return {
        'menu_name': menu['menu_name'],
        'menu_path': menu['menu_path'],
        'page_type': 'object_list',
        'object_types': json.dumps(menu['object_types'], ensure_ascii=False),
        'primary_object_type': primary,
        'bo_bindings': json.dumps([{
            'bo_id': primary, 'role': 'primary',
            'include_actions': ['create', 'read', 'update', 'delete', 'list'],
        }], ensure_ascii=False),
        'required_permissions': json.dumps(
            menu['required_permissions'], ensure_ascii=False),
        'required_any_permission': 0,
        'data_permission_hint': json.dumps({
            'resource_types': menu['object_types'],
            'message': '建议分配%s数据权限' % menu['menu_name'],
        }, ensure_ascii=False),
        'page_config': '{}',
        'parent_menu': PARENT_MENU,
        'icon': menu.get('icon'),
        'description': menu['description'],
        'sort_order': menu['sort_order'],
        'is_active': 1,
        'show_in_sidebar': 1,
        'auto_generated': 0,
    }


def _upsert_menu(conn, menu: Dict[str, Any]) -> None:
    payload = _menu_payload(menu)
    row = _one(conn, 'SELECT id FROM menus WHERE menu_code=?',
               (menu['menu_code'],))
    if row is None:
        payload['menu_code'] = menu['menu_code']
        columns = list(payload.keys())
        conn.execute(
            'INSERT INTO menus (%s) VALUES (%s)' % (
                ', '.join(columns), ', '.join(['?'] * len(columns))),
            tuple(payload[col] for col in columns))
        return
    assignments = ', '.join('%s=?' % col for col in payload)
    conn.execute('UPDATE menus SET %s WHERE id=?' % assignments,
                 tuple(payload.values()) + (int(row[0]),))


def _apply(conn) -> Dict[str, Any]:
    missing = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing))

    for code, name in PERMISSIONS:
        if not _one(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, name))
    perm_rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                      ('quality_calibration%',))
    found = {str(row[0]): int(row[1]) for row in perm_rows}
    missing_perm = [code for code, _n in PERMISSIONS if code not in found]
    if missing_perm:
        raise RuntimeError('权限行写入失败: %s' % ', '.join(missing_perm))

    set_ids: Dict[str, int] = {}
    for name in (VIEWER_SET_NAME, EDITOR_SET_NAME):
        set_id = _set_id(conn, name)
        if set_id is not None:
            set_ids[name] = set_id

    for name, codes in ((VIEWER_SET_NAME, VIEWER_GRANTS),
                        (EDITOR_SET_NAME, EDITOR_GRANTS)):
        set_id = set_ids.get(name)
        if set_id is None:
            print('[v644] 跳过缺失内置权限集授权: %s' % name)
            continue
        for code in codes:
            _grant(conn, set_id, found[code])

    if not _one(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (PARENT_MENU,)):
        raise RuntimeError('缺少父菜单 %s，无法挂载校准菜单' % PARENT_MENU)
    for menu in MENUS:
        _upsert_menu(conn, menu)

    return {'set_ids': set_ids, 'menus': len(MENUS)}


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v644] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v644] 完成: 权限=%d 权限集=%s 菜单=%d'
              % (len(PERMISSIONS), sorted(result['set_ids']), result['menus']))
        return True
    except Exception as error:
        conn.rollback()
        print('[v644] 失败: %s' % error)
        raise
    finally:
        conn.close()


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v644 verify] FAIL: %s' % '; '.join(problems))
        return False

    perm_rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                      ('quality_calibration%',))
    perms = {str(row[0]): int(row[1]) for row in perm_rows}
    missing_perm = [code for code, _n in PERMISSIONS if code not in perms]
    if missing_perm:
        problems.append('缺权限 %s' % ','.join(missing_perm))

    for name, expected in ((VIEWER_SET_NAME, VIEWER_GRANTS),
                           (EDITOR_SET_NAME, EDITOR_GRANTS)):
        set_id = _set_id(conn, name)
        if set_id is None:
            problems.append('缺权限集 %s' % name)
            continue
        rows = _rows(
            conn,
            'SELECT p.code FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id=psp.permission_id '
            'WHERE psp.permission_set_id=? AND psp.granted=1', (set_id,))
        codes = {str(row[0]) for row in rows}
        lacking = [c for c in expected if c not in codes]
        if lacking:
            problems.append('%s 缺授权 %s' % (name, ','.join(lacking)))
    editor_id = _set_id(conn, EDITOR_SET_NAME)
    viewer_id = _set_id(conn, VIEWER_SET_NAME)
    if editor_id is not None:
        rows = _rows(
            conn,
            'SELECT p.code FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id=psp.permission_id '
            'WHERE psp.permission_set_id=? AND psp.granted=1', (editor_id,))
        codes = {str(row[0]) for row in rows}
        if 'quality_calibration:manage' not in codes or \
                'quality_calibration_spec:manage' not in codes:
            problems.append('编辑者缺 manage 授权')
    if viewer_id is not None:
        rows = _rows(
            conn,
            'SELECT p.code FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id=psp.permission_id '
            'WHERE psp.permission_set_id=? AND psp.granted=1', (viewer_id,))
        codes = {str(row[0]) for row in rows}
        if 'quality_calibration:manage' in codes or \
                'quality_calibration_spec:manage' in codes:
            problems.append('查看者不应持有 manage 授权')

    for menu in MENUS:
        row = _one(
            conn,
            'SELECT parent_menu, show_in_sidebar, is_active, required_permissions '
            'FROM menus WHERE menu_code=?', (menu['menu_code'],))
        if row is None:
            problems.append('缺菜单 %s' % menu['menu_code'])
            continue
        if row[0] != PARENT_MENU:
            problems.append('%s parent_menu=%s' % (menu['menu_code'], row[0]))
        if int(row[1] or 0) != 1 or int(row[2] or 0) != 1:
            problems.append('%s sidebar/active 未启用' % menu['menu_code'])
        try:
            req = json.loads(row[3] or '[]')
        except Exception:
            req = []
        if sorted(req) != sorted(menu['required_permissions']):
            problems.append('%s required_permissions 不一致' % menu['menu_code'])
        if any(not str(code).startswith('quality_') for code in req):
            problems.append('%s 引用非 quality_* 权限' % menu['menu_code'])

    if problems:
        print('[v644 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v644 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v644 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn) -> None:
    for menu in MENUS:
        if _table_exists(conn, 'menu_permissions'):
            conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                         (menu['menu_code'],))
        conn.execute('DELETE FROM menus WHERE menu_code=?', (menu['menu_code'],))

    for code, _name in PERMISSIONS:
        row = _one(conn, 'SELECT id FROM permissions WHERE code=?', (code,))
        if not row:
            continue
        permission_id = int(row[0])
        conn.execute(
            'DELETE FROM permission_set_permissions WHERE permission_id=?',
            (permission_id,))
        conn.execute('DELETE FROM permissions WHERE id=?', (permission_id,))


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        _rollback_conn(conn)
        conn.commit()
        print('[v644 rollback] 完成（删除校准权限/授权/菜单）')
        return True
    except Exception as error:
        conn.rollback()
        print('[v644 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """在已打开连接上执行校准权限种子（双后端 / 测试复用，本函数负责提交）。"""
    _apply(conn)
    conn.commit()
    return True


def rollback_conn(conn) -> bool:
    _rollback_conn(conn)
    conn.commit()
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v644 pg] 失败: %s' % error)
        return False


downgrade = rollback
