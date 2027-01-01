# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式对齐权限集/菜单/议题编号绑定（零 DDL）。
"""v632 — 质量主数据启用单源对齐（权限集 / 菜单 / 议题编号绑定）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §4.2（T-Q1）
范围（零 DDL，数据行对齐，可重复执行）:
  1. 默认权限集（按 permission_sets.name 定位）补齐 9 条 quality_* 授权：
     · 查看者 = quality_inspection:read + quality_characteristic:manage +
                quality_plan:manage
     · 编辑者 = 查看者全部 + quality_inspection:create/record/complete/cancel
                + quality_plan:approve
     · 系统管理员保持 `*` 不动；quality_inspection:override_release 不授默认集；
  2. 从查看者/编辑者移除旧 inspection* 授权行（只删 permission_set_permissions，
     不删 permissions 行）；
  3. 幂等 upsert v344 的 3 条质量菜单（quality-characteristics /
     quality-inspection-plans / quality-inspections），parent_menu='quality-management'、
     show_in_sidebar=1、required_permissions 全为 quality_*；
  4. 删除旧 3 条菜单（inspection-management / inspection-plan-management /
     inspection-characteristic-management），不删父菜单；
  5. 回填 case_types(QUALITY).number_sequence_id → number_sequences(code='CASE_NO',
     status='active')（仅当为 NULL；缺序列则失败）。

回滚（rollback）：
  · 删除查看者/编辑者上由本迁移新增的 quality_* 授权（保留 v632 前已有的
    quality_inspection:read / quality_inspection:create）；
  · 删除 3 条新菜单并恢复旧 3 条菜单；
  · case_types(QUALITY).number_sequence_id 指向 CASE_NO 时复位为 NULL。
  旧 inspection* 授权行不自动回填（原始授权集合因库而异，见 spec §7.2）。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

VIEWER_SET_NAME = '查看者'
EDITOR_SET_NAME = '编辑者'

#: 唯一权限真源（v344 PERMISSIONS 的 9 条）
QUALITY_PERMISSIONS: Tuple[str, ...] = (
    'quality_characteristic:manage',
    'quality_plan:manage',
    'quality_plan:approve',
    'quality_inspection:read',
    'quality_inspection:create',
    'quality_inspection:record',
    'quality_inspection:complete',
    'quality_inspection:cancel',
    'quality_inspection:override_release',
)

VIEWER_GRANTS: Tuple[str, ...] = (
    'quality_inspection:read',
    'quality_characteristic:manage',
    'quality_plan:manage',
)

EDITOR_GRANTS: Tuple[str, ...] = (
    'quality_inspection:read',
    'quality_inspection:create',
    'quality_inspection:record',
    'quality_inspection:complete',
    'quality_inspection:cancel',
    'quality_characteristic:manage',
    'quality_plan:manage',
    'quality_plan:approve',
)

#: v632 之前默认权限集已持有的 quality_* 授权（rollback 时保留）
_PREEXISTING_QUALITY_GRANTS = {
    VIEWER_SET_NAME: ('quality_inspection:read',),
    EDITOR_SET_NAME: ('quality_inspection:read', 'quality_inspection:create'),
}

_OLD_PERMISSION_PREFIXES: Tuple[str, ...] = (
    'inspection:',
    'inspection_line:',
    'inspection_plan:',
    'inspection_plan_line:',
    'inspection_characteristic:',
)

OLD_MENU_CODES: Tuple[str, ...] = (
    'inspection-management',
    'inspection-plan-management',
    'inspection-characteristic-management',
)

PARENT_MENU = 'quality-management'

#: 与 v344 MENUS 逐字段一致（额外指定 parent_menu / show_in_sidebar=1）
QUALITY_MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'quality-characteristics',
        'menu_name': '检验项',
        'menu_path': '/quality/characteristics',
        'primary_object_type': 'inspection_characteristic',
        'object_types': ['inspection_characteristic'],
        'required_permissions': ['quality_characteristic:manage'],
        'icon': 'ListChecks',
        'sort_order': 80,
        'description': '检验项主数据（数据类型 / 规格上下限 / 单位）',
    },
    {
        'menu_code': 'quality-inspection-plans',
        'menu_name': '检验计划',
        'menu_path': '/quality/inspection-plans',
        'primary_object_type': 'inspection_plan',
        'object_types': ['inspection_plan', 'inspection_plan_line'],
        'required_permissions': ['quality_plan:manage', 'quality_plan:approve'],
        'icon': 'ClipboardCheck',
        'sort_order': 81,
        'description': '按物料 / 供应商 / 组织定义检验规则',
    },
    {
        'menu_code': 'quality-inspections',
        'menu_name': '检验单',
        'menu_path': '/quality/inspections',
        'primary_object_type': 'inspection',
        'object_types': ['inspection', 'inspection_line'],
        'required_permissions': [
            'quality_inspection:read', 'quality_inspection:create',
            'quality_inspection:record', 'quality_inspection:complete',
            'quality_inspection:cancel',
        ],
        'icon': 'BadgeCheck',
        'sort_order': 82,
        'description': '收货在线检验与库存临时检验',
    },
)

#: 旧 3 条菜单的最小定义（rollback 恢复用；与 init_menu_permissions.py v434 定义一致）
_OLD_MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'inspection-management',
        'menu_name': '质量检验',
        'menu_path': '/quality/inspection',
        'icon': 'CircleCheck',
        'color': '#f97316',
        'sort_order': 110,
        'primary_object_type': 'inspection',
        'object_types': ['inspection'],
        'required_permissions': [
            'inspection:create', 'inspection:read',
            'inspection:update', 'inspection:delete',
        ],
        'description': '检验单（来料 / 过程 / 出货检验）',
    },
    {
        'menu_code': 'inspection-plan-management',
        'menu_name': '检验计划',
        'menu_path': '/quality/inspection-plan',
        'icon': 'DocumentChecked',
        'color': '#f97316',
        'sort_order': 111,
        'primary_object_type': 'inspection_plan',
        'object_types': ['inspection_plan'],
        'required_permissions': [
            'inspection_plan:create', 'inspection_plan:read',
            'inspection_plan:update', 'inspection_plan:delete',
        ],
        'description': '检验计划与抽样规则',
    },
    {
        'menu_code': 'inspection-characteristic-management',
        'menu_name': '检验特性',
        'menu_path': '/quality/inspection-characteristic',
        'icon': 'List',
        'color': '#f97316',
        'sort_order': 112,
        'primary_object_type': 'inspection_characteristic',
        'object_types': ['inspection_characteristic'],
        'required_permissions': [
            'inspection_characteristic:create',
            'inspection_characteristic:read',
            'inspection_characteristic:update',
            'inspection_characteristic:delete',
        ],
        'description': '检验特性目录',
    },
)

_REQUIRED_TABLES = (
    'permissions', 'permission_sets', 'permission_set_permissions',
    'menus', 'case_types', 'number_sequences',
)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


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


def _permission_ids(conn) -> Dict[str, int]:
    rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                 ('quality_%',))
    found = {str(row[0]): int(row[1]) for row in rows}
    missing = [code for code in QUALITY_PERMISSIONS if code not in found]
    if missing:
        raise RuntimeError('缺少 quality_* 权限行（请先执行 v344）: %s'
                           % ', '.join(missing))
    return {code: found[code] for code in QUALITY_PERMISSIONS}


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
    """幂等应用 v632 全部变更（调用方负责 commit / rollback）。"""
    missing_tables = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing_tables:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing_tables))

    # 1/2. 默认权限集授权对齐
    perm = _permission_ids(conn)
    set_ids = {}
    for name in (VIEWER_SET_NAME, EDITOR_SET_NAME):
        set_id = _set_id(conn, name)
        if set_id is not None:
            set_ids[name] = set_id

    for name, codes in ((VIEWER_SET_NAME, VIEWER_GRANTS),
                        (EDITOR_SET_NAME, EDITOR_GRANTS)):
        set_id = set_ids.get(name)
        if set_id is None:
            print('[v632] 跳过缺失内置权限集授权: %s' % name)
            continue
        for code in codes:
            _grant(conn, set_id, perm[code])

    old_perm_rows = _rows(
        conn, 'SELECT id FROM permissions WHERE ' + ' OR '.join(
            ['code LIKE ?'] * len(_OLD_PERMISSION_PREFIXES)),
        tuple(prefix + '%' for prefix in _OLD_PERMISSION_PREFIXES))
    old_perm_ids = [int(row[0]) for row in old_perm_rows]
    if old_perm_ids and set_ids:
        placeholders = ','.join(['?'] * len(old_perm_ids))
        conn.execute(
            'DELETE FROM permission_set_permissions WHERE permission_set_id IN (%s) '
            'AND permission_id IN (%s)'
            % (','.join(['?'] * len(set_ids)), placeholders),
            tuple(set_ids.values()) + tuple(old_perm_ids))

    # 3/4. 菜单单源对齐
    if not _one(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (PARENT_MENU,)):
        raise RuntimeError('缺少父菜单 %s，无法挂载质量菜单' % PARENT_MENU)
    for menu in QUALITY_MENUS:
        _upsert_menu(conn, menu)
    conn.execute(
        'DELETE FROM menus WHERE menu_code IN (%s)'
        % ','.join(['?'] * len(OLD_MENU_CODES)), tuple(OLD_MENU_CODES))

    # 5. 议题编号绑定（仅 NULL 回填）
    case_row = _one(conn,
                    'SELECT id, number_sequence_id FROM case_types WHERE code=?',
                    ('QUALITY',))
    if case_row is None:
        raise RuntimeError('缺少 case_types(QUALITY)，请先执行 v344')
    seq_row = _one(conn,
                   "SELECT id FROM number_sequences WHERE code='CASE_NO' "
                   "AND status='active' ORDER BY id LIMIT 1")
    if seq_row is None:
        raise RuntimeError("缺少 number_sequences(code='CASE_NO', status='active')")
    case_id = int(case_row[0])
    current_seq = case_row[1]
    if current_seq is None:
        conn.execute(
            'UPDATE case_types SET number_sequence_id=? '
            'WHERE id=? AND number_sequence_id IS NULL', (int(seq_row[0]), case_id))

    return {
        'set_ids': set_ids,
        'removed_old_grants': len(old_perm_ids),
        'case_type_id': case_id,
        'case_sequence_bound': current_seq is None,
    }


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v632] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v632] 完成: 权限集对齐=%s 旧授权清理权限数=%s 菜单=3 议题编号回填=%s'
              % (sorted(result['set_ids']), result['removed_old_grants'],
                 result['case_sequence_bound']))
        return True
    except Exception as error:
        conn.rollback()
        print('[v632] 失败: %s' % error)
        raise
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """在已打开连接上执行数据对齐（双后端 / 测试复用，本函数负责提交）。"""
    result = _apply(conn)
    conn.commit()
    print('[v632] 完成: 权限集对齐=%s 旧授权清理权限数=%s 菜单=3 议题编号回填=%s'
          % (sorted(result['set_ids']), result['removed_old_grants'],
             result['case_sequence_bound']))
    return True


def rollback_conn(conn) -> bool:
    _rollback_conn(conn)
    conn.commit()
    print('[v632 rollback] 完成（保留 v632 前既有 quality_* 授权）')
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def _verify_conn(conn) -> bool:
    ok = True
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v632 verify] FAIL: %s' % '; '.join(problems))
        return False

    perm_rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                      ('quality_%',))
    perms = {str(row[0]): int(row[1]) for row in perm_rows}
    missing_perm = [c for c in QUALITY_PERMISSIONS if c not in perms]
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
        old = sorted(c for c in codes if c.startswith('inspection'))
        if old:
            problems.append('%s 仍持有旧授权 %s' % (name, ','.join(old)))
    editor_id = _set_id(conn, EDITOR_SET_NAME)
    if editor_id is not None:
        row = _one(
            conn,
            'SELECT 1 FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id=psp.permission_id '
            "WHERE psp.permission_set_id=? AND p.code='quality_inspection:override_release'",
            (editor_id,))
        if row:
            problems.append('编辑者不应持有 override_release')

    for menu in QUALITY_MENUS:
        row = _one(
            conn,
            'SELECT parent_menu, show_in_sidebar, required_permissions, is_active '
            'FROM menus WHERE menu_code=?', (menu['menu_code'],))
        if row is None:
            problems.append('缺菜单 %s' % menu['menu_code'])
            continue
        if row[0] != PARENT_MENU:
            problems.append('%s parent_menu=%s' % (menu['menu_code'], row[0]))
        if int(row[1] or 0) != 1 or int(row[3] or 0) != 1:
            problems.append('%s sidebar/active 未启用' % menu['menu_code'])
        try:
            req = json.loads(row[2] or '[]')
        except Exception:
            req = []
        if sorted(req) != sorted(menu['required_permissions']):
            problems.append('%s required_permissions 不一致' % menu['menu_code'])
        if any(not str(code).startswith('quality_') for code in req):
            problems.append('%s 引用非 quality_* 权限' % menu['menu_code'])

    old_menus = _rows(
        conn, 'SELECT menu_code FROM menus WHERE menu_code IN (%s)'
        % ','.join(['?'] * len(OLD_MENU_CODES)), tuple(OLD_MENU_CODES))
    if old_menus:
        problems.append('旧菜单仍存在 %s' % ','.join(str(r[0]) for r in old_menus))

    case_row = _one(conn,
                    'SELECT number_sequence_id FROM case_types WHERE code=?',
                    ('QUALITY',))
    seq_row = _one(conn,
                   "SELECT id FROM number_sequences WHERE code='CASE_NO' "
                   "AND status='active' ORDER BY id LIMIT 1")
    if case_row is None:
        problems.append('缺 case_types(QUALITY)')
    elif seq_row is None:
        problems.append('缺 CASE_NO 序列')
    elif case_row[0] is None or int(case_row[0]) != int(seq_row[0]):
        problems.append('QUALITY.number_sequence_id 未绑定 CASE_NO')

    if problems:
        print('[v632 verify] FAIL: %s' % '; '.join(problems))
        ok = False
    else:
        print('[v632 verify] PASS')
    return ok


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v632 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn) -> None:
    perm_rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                      ('quality_%',))
    perms = {str(row[0]): int(row[1]) for row in perm_rows}
    for name in (VIEWER_SET_NAME, EDITOR_SET_NAME):
        set_id = _set_id(conn, name)
        if set_id is None:
            continue
        keep = set(_PREEXISTING_QUALITY_GRANTS.get(name, ()))
        for code in QUALITY_PERMISSIONS:
            if code in keep or code not in perms:
                continue
            conn.execute(
                'DELETE FROM permission_set_permissions '
                'WHERE permission_set_id=? AND permission_id=?',
                (set_id, perms[code]))

    for menu in QUALITY_MENUS:
        conn.execute('DELETE FROM menus WHERE menu_code=?', (menu['menu_code'],))

    if _one(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (PARENT_MENU,)):
        for old in _OLD_MENUS:
            if _one(conn, 'SELECT 1 FROM menus WHERE menu_code=?',
                    (old['menu_code'],)):
                continue
            primary = old['primary_object_type']
            conn.execute(
                'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
                'object_types, primary_object_type, bo_bindings, required_permissions, '
                'required_any_permission, data_permission_hint, page_config, '
                'parent_menu, icon, color, description, sort_order, is_active, '
                'show_in_sidebar, auto_generated) '
                "VALUES (?, ?, ?, 'object_list', ?, ?, ?, ?, 0, ?, '{}', ?, ?, ?, ?, ?, 1, 0, 0)",
                (old['menu_code'], old['menu_name'], old['menu_path'],
                 json.dumps(old['object_types'], ensure_ascii=False), primary,
                 json.dumps([{'bo_id': primary, 'role': 'primary',
                              'include_actions': ['create', 'read', 'update',
                                                  'delete', 'list']}],
                            ensure_ascii=False),
                 json.dumps(old['required_permissions'], ensure_ascii=False),
                 json.dumps({'resource_types': old['object_types'],
                             'message': '建议分配%s数据权限' % old['menu_name']},
                            ensure_ascii=False),
                 PARENT_MENU, old['icon'], old['color'], old['description'],
                 old['sort_order']))

    seq_row = _one(conn,
                   "SELECT id FROM number_sequences WHERE code='CASE_NO' "
                   "AND status='active' ORDER BY id LIMIT 1")
    if seq_row is not None:
        conn.execute(
            'UPDATE case_types SET number_sequence_id=NULL '
            "WHERE code='QUALITY' AND number_sequence_id=?", (int(seq_row[0]),))


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        _rollback_conn(conn)
        conn.commit()
        print('[v632 rollback] 完成（保留 v632 前既有 quality_* 授权）')
        return True
    except Exception as error:
        conn.rollback()
        print('[v632 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：与 SQLite 相同的数据对齐逻辑（表结构已在 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v632 pg] 失败: %s' % error)
        return False


downgrade = rollback
