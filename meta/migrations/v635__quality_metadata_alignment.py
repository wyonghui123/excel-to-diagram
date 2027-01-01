# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐质量枚举/read 权限码/默认集授权/菜单 required_permissions（零 DDL）。
"""v635 — 质量主数据元数据对齐（P1 T-Q5b 枚举绑定 + T-Q5d read 权限码 9→11）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §10.4（T-Q5b / T-Q5d）
范围（零 DDL，数据行对齐，可重复执行）:
  1. 新增枚举类型 quality_inspection_type（receiving / inventory / production）
     与 quality_severity（critical / major / minor），并补齐 enum_values；
  2. 新增 read 权限码 quality_characteristic:read / quality_plan:read（9→11）；
  3. 默认权限集对齐：
     · 查看者 = quality_inspection:read + quality_characteristic:read + quality_plan:read
       （回收 v632 授予查看者的 quality_characteristic:manage / quality_plan:manage）；
     · 编辑者 = 查看者全部 + quality_characteristic:manage + quality_plan:manage
       + quality_plan:approve + quality_inspection:create/record/complete/cancel；
     · 系统管理员保持 `*` 不动；override_release 仍不授默认集；
  4. 3 条质量菜单 required_permissions 收敛为对应 read 码
     （查看者 3 菜单可见；创建/维护动作仍由 schema/action 的 manage/create 权限控制）。

回滚（rollback）：
  · 恢复 v632 的 3 条菜单 required_permissions；
  · 删除默认集上的 2 个新 read 授权并恢复查看者 manage 授权；
  · 删除新增的 2 个权限行与 2 个枚举类型（含 enum_values）。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

VIEWER_SET_NAME = '查看者'
EDITOR_SET_NAME = '编辑者'

NEW_PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ('quality_characteristic:read', '检验项查看'),
    ('quality_plan:read', '检验计划查看'),
)

VIEWER_GRANTS: Tuple[str, ...] = (
    'quality_inspection:read',
    'quality_characteristic:read',
    'quality_plan:read',
)

EDITOR_GRANTS: Tuple[str, ...] = (
    'quality_inspection:read',
    'quality_inspection:create',
    'quality_inspection:record',
    'quality_inspection:complete',
    'quality_inspection:cancel',
    'quality_characteristic:read',
    'quality_characteristic:manage',
    'quality_plan:read',
    'quality_plan:manage',
    'quality_plan:approve',
)

#: 查看者在 v632 被授予、本轮回收的 manage 授权
VIEWER_REVOKED_GRANTS: Tuple[str, ...] = (
    'quality_characteristic:manage',
    'quality_plan:manage',
)

ENUM_TYPES: Tuple[Dict[str, Any], ...] = (
    {
        'id': 'quality_inspection_type',
        'name': '检验类型',
        'description': '质量检验类型（P0 产出 receiving/inventory；production 为 P1 预留）',
        'values': (
            ('receiving', '收货检验', 'Receiving'),
            ('inventory', '库存检验', 'Inventory'),
            ('production', '生产检验（P1 预留）', 'Production'),
        ),
    },
    {
        'id': 'quality_severity',
        'name': '严重度',
        'description': '质量检验严重度（检验项主数据 / 检验行快照）',
        'values': (
            ('critical', '严重', 'Critical'),
            ('major', '主要', 'Major'),
            ('minor', '次要', 'Minor'),
        ),
    },
)

#: 本轮菜单 required_permissions 收敛结果
MENU_REQUIRED: Dict[str, List[str]] = {
    'quality-characteristics': ['quality_characteristic:read'],
    'quality-inspection-plans': ['quality_plan:read'],
    'quality-inspections': ['quality_inspection:read'],
}

#: v632 的菜单 required_permissions（rollback 恢复用）
MENU_REQUIRED_PREV: Dict[str, List[str]] = {
    'quality-characteristics': ['quality_characteristic:manage'],
    'quality-inspection-plans': ['quality_plan:manage', 'quality_plan:approve'],
    'quality-inspections': [
        'quality_inspection:read', 'quality_inspection:create',
        'quality_inspection:record', 'quality_inspection:complete',
        'quality_inspection:cancel',
    ],
}

_ALL_QUALITY_PERMISSIONS: Tuple[str, ...] = tuple(sorted({
    code for code, _label in NEW_PERMISSIONS
} | set(VIEWER_GRANTS) | set(EDITOR_GRANTS) | set(VIEWER_REVOKED_GRANTS)))

_REQUIRED_TABLES = (
    'permissions', 'permission_sets', 'permission_set_permissions',
    'menus', 'enum_types', 'enum_values',
)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py',
            'v632__quality_master_data_alignment.py']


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


def _revoke(conn, set_id: int, permission_id: int) -> None:
    conn.execute(
        'DELETE FROM permission_set_permissions '
        'WHERE permission_set_id=? AND permission_id=?',
        (set_id, permission_id))


def _seed_enums(conn) -> None:
    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, ?)",
                (type_id, item['name'], item['description'], _now()))
        for sort_order, (code, label, name_en) in enumerate(item['values'], start=1):
            if _one(conn, 'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)):
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?)',
                (type_id, code, label, name_en, sort_order, _now()))


def _seed_permissions(conn) -> Dict[str, int]:
    for code, name in NEW_PERMISSIONS:
        if _one(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            continue
        conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                     (code, name))
    rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                 ('quality_%',))
    found = {str(row[0]): int(row[1]) for row in rows}
    missing = [code for code in _ALL_QUALITY_PERMISSIONS if code not in found]
    if missing:
        raise RuntimeError('缺少 quality_* 权限行（请先执行 v344/v632）: %s'
                           % ', '.join(missing))
    return {code: found[code] for code in _ALL_QUALITY_PERMISSIONS}


def _apply(conn) -> Dict[str, Any]:
    """幂等应用 v635 全部变更（调用方负责 commit / rollback）。"""
    missing_tables = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing_tables:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing_tables))

    _seed_enums(conn)
    perm = _seed_permissions(conn)

    set_ids: Dict[str, int] = {}
    for name in (VIEWER_SET_NAME, EDITOR_SET_NAME):
        set_id = _set_id(conn, name)
        if set_id is not None:
            set_ids[name] = set_id

    viewer_id = set_ids.get(VIEWER_SET_NAME)
    if viewer_id is not None:
        for code in VIEWER_GRANTS:
            _grant(conn, viewer_id, perm[code])
        for code in VIEWER_REVOKED_GRANTS:
            _revoke(conn, viewer_id, perm[code])

    editor_id = set_ids.get(EDITOR_SET_NAME)
    if editor_id is not None:
        for code in EDITOR_GRANTS:
            _grant(conn, editor_id, perm[code])
    if not set_ids:
        print('[v635] 跳过缺失内置权限集授权: %s / %s'
              % (VIEWER_SET_NAME, EDITOR_SET_NAME))

    for menu_code, required in MENU_REQUIRED.items():
        row = _one(conn, 'SELECT id FROM menus WHERE menu_code=?', (menu_code,))
        if row is None:
            raise RuntimeError('缺少质量菜单 %s，请先执行 v632' % menu_code)
        conn.execute(
            'UPDATE menus SET required_permissions=? WHERE id=?',
            (json.dumps(required, ensure_ascii=False), int(row[0])))

    return {'set_ids': set_ids, 'menu_count': len(MENU_REQUIRED)}


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v635] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v635] 完成: 权限集=%s 菜单=%s 枚举=2 新权限=2'
              % (sorted(result['set_ids']), result['menu_count']))
        return True
    except Exception as error:
        conn.rollback()
        print('[v635] 失败: %s' % error)
        raise
    finally:
        conn.close()


def _verify_conn(conn) -> bool:
    ok = True
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v635 verify] FAIL: %s' % '; '.join(problems))
        return False

    rows = _rows(conn, 'SELECT code FROM permissions WHERE code LIKE ?',
                 ('quality_%',))
    perms = {str(row[0]) for row in rows}
    missing_perm = [c for c in _ALL_QUALITY_PERMISSIONS if c not in perms]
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
        codes = {str(row[0]) for row in rows if str(row[0]).startswith('quality_')}
        if codes != set(expected):
            problems.append('%s 授权不一致: %s' % (name, sorted(codes ^ set(expected))))
    editor_id = _set_id(conn, EDITOR_SET_NAME)
    if editor_id is not None:
        if _one(conn,
                'SELECT 1 FROM permission_set_permissions psp '
                'JOIN permissions p ON p.id=psp.permission_id '
                "WHERE psp.permission_set_id=? AND p.code='quality_inspection:override_release'",
                (editor_id,)):
            problems.append('编辑者不应持有 override_release')

    for menu_code, required in MENU_REQUIRED.items():
        row = _one(conn, 'SELECT required_permissions FROM menus WHERE menu_code=?',
                   (menu_code,))
        if row is None:
            problems.append('缺菜单 %s' % menu_code)
            continue
        try:
            actual = json.loads(row[0] or '[]')
        except Exception:
            actual = []
        if sorted(actual) != sorted(required):
            problems.append('%s required_permissions=%s' % (menu_code, actual))

    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            problems.append('缺枚举类型 %s' % type_id)
            continue
        rows = _rows(conn, 'SELECT code FROM enum_values WHERE enum_type_id=?',
                     (type_id,))
        codes = {str(row[0]) for row in rows}
        expected = {value[0] for value in item['values']}
        if not expected <= codes:
            problems.append('%s 缺枚举值 %s' % (type_id, sorted(expected - codes)))

    if problems:
        print('[v635 verify] FAIL: %s' % '; '.join(problems))
        ok = False
    else:
        print('[v635 verify] PASS')
    return ok


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v635 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn) -> None:
    for menu_code, required in MENU_REQUIRED_PREV.items():
        conn.execute(
            'UPDATE menus SET required_permissions=? WHERE menu_code=?',
            (json.dumps(required, ensure_ascii=False), menu_code))

    viewer_id = _set_id(conn, VIEWER_SET_NAME)
    new_codes = [code for code, _label in NEW_PERMISSIONS]

    def _perm_id(code: str) -> Optional[int]:
        row = _one(conn, 'SELECT id FROM permissions WHERE code=?', (code,))
        return int(row[0]) if row else None

    for code in new_codes:
        perm_id = _perm_id(code)
        if perm_id is None:
            continue
        conn.execute('DELETE FROM permission_set_permissions WHERE permission_id=?',
                     (perm_id,))
        conn.execute('DELETE FROM permissions WHERE id=?', (perm_id,))

    if viewer_id is not None:
        for code in VIEWER_REVOKED_GRANTS:
            perm_id = _perm_id(code)
            if perm_id is not None:
                _grant(conn, viewer_id, perm_id)

    for item in ENUM_TYPES:
        type_id = item['id']
        conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
        conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        _rollback_conn(conn)
        conn.commit()
        print('[v635 rollback] 完成（恢复 v632 权限集/菜单状态）')
        return True
    except Exception as error:
        conn.rollback()
        print('[v635 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """在已打开连接上执行元数据对齐（双后端 / 测试复用，本函数负责提交）。"""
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
    """PG 幂等迁移：与 SQLite 相同的数据对齐逻辑（表结构已在 PG 基线）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v635 pg] 失败: %s' % error)
        return False


downgrade = rollback
