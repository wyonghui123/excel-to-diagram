# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐 AQL 抽样方案权限 / 授权 / 菜单与启用方式参数（零 DDL）。
"""v648 — AQL 抽样方案权限、菜单与抽样方式开关种子（P2-5）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.3 P2-B1
范围（零 DDL，数据行对齐，可重复执行）:
  1. 新增 2 条显式权限（显式质量权限 16→18）：
     · quality_sampling_plan:read / quality_sampling_plan:manage
     框架自动派生 CRUD sampling_plan:* 仅平台派生，不进权限集、不被菜单引用；
  2. 默认权限集对齐：
     · 查看者 + quality_sampling_plan:read
     · 编辑者 + quality_sampling_plan:read、quality_sampling_plan:manage
  3. 幂等 upsert 质量菜单（挂 quality-management 下，show_in_sidebar=1）：
     · quality-aql-sampling-plans（/quality/aql-sampling-plans）
  4. 控制参数 quality.sampling.enabled_methods 追加 aql（幂等，不重复）：
     · control_parameter_defs.default_value
     · control_parameter_values 全局值行（org/document_type/line_type/item_group 均空）
     缺参数表的精简夹具跳过；不覆盖运维已改的其他方式顺序。

回滚（rollback）：删除菜单/授权/权限行，并从 enabled_methods 去掉 aql。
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
PARAM_PARAM_ENABLED_METHODS = 'quality.sampling.enabled_methods'
AQL_METHOD = 'aql'

PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ('quality_sampling_plan:read', 'AQL 抽样方案查看'),
    ('quality_sampling_plan:manage', 'AQL 抽样方案维护'),
)
VIEWER_GRANTS: Tuple[str, ...] = ('quality_sampling_plan:read',)
EDITOR_GRANTS: Tuple[str, ...] = (
    'quality_sampling_plan:read', 'quality_sampling_plan:manage',
)

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'quality-aql-sampling-plans',
        'menu_name': 'AQL 抽样方案',
        'menu_path': '/quality/aql-sampling-plans',
        'primary_object_type': 'sampling_plan',
        'object_types': ['sampling_plan'],
        'required_permissions': ['quality_sampling_plan:read'],
        'icon': 'Grid',
        'sort_order': 85,
        'description': 'AQL 抽样方案主数据（标准/版本/检验水平/AQL/批量区间 → 码字、样本量、Ac/Re）',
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
            'v638__quality_sampling_policy_seed.py',
            'v647__quality_aql_sampling_plans.py']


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
        conn.execute('UPDATE permission_set_permissions SET granted=1 WHERE id=?',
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
    row = _one(conn, 'SELECT id FROM menus WHERE menu_code=?', (menu['menu_code'],))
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


def _append_aql(raw: Any) -> Tuple[str, bool]:
    parts = [part.strip() for part in str(raw or '').split(',') if part.strip()]
    lowered = [part.lower() for part in parts]
    if AQL_METHOD in lowered:
        return ','.join(parts), False
    parts.append(AQL_METHOD)
    return ','.join(parts), True


def _remove_aql(raw: Any) -> Tuple[str, bool]:
    parts = [part.strip() for part in str(raw or '').split(',') if part.strip()]
    kept = [part for part in parts if part.lower() != AQL_METHOD]
    return ','.join(kept), len(kept) != len(parts)


def _enable_aql_param(conn) -> Dict[str, Any]:
    result = {'def_updated': False, 'value_updated': False, 'skipped': False}
    if not _table_exists(conn, 'control_parameter_defs'):
        result['skipped'] = True
        return result
    row = _one(
        conn,
        'SELECT id, default_value FROM control_parameter_defs WHERE code=? '
        "AND status='active' ORDER BY id LIMIT 1", (PARAM_PARAM_ENABLED_METHODS,))
    if row is None:
        result['skipped'] = True
        return result
    def_id, def_value = int(row[0]), row[1]
    new_default, changed = _append_aql(def_value)
    if changed:
        conn.execute('UPDATE control_parameter_defs SET default_value=? WHERE id=?',
                     (new_default, def_id))
        result['def_updated'] = True
    if not _table_exists(conn, 'control_parameter_values'):
        return result
    val_row = _one(
        conn,
        'SELECT id, value FROM control_parameter_values WHERE control_parameter_id=? '
        'AND org_id IS NULL AND document_type_id IS NULL '
        'AND line_type_id IS NULL AND item_group_id IS NULL ORDER BY id LIMIT 1',
        (def_id,))
    if val_row is None:
        return result
    val_id, val_value = int(val_row[0]), val_row[1]
    new_value, changed_val = _append_aql(val_value)
    if changed_val:
        conn.execute('UPDATE control_parameter_values SET value=? WHERE id=?',
                     (new_value, val_id))
        result['value_updated'] = True
    return result


def _disable_aql_param(conn) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        return
    row = _one(
        conn,
        'SELECT id, default_value FROM control_parameter_defs WHERE code=? '
        'ORDER BY id LIMIT 1', (PARAM_PARAM_ENABLED_METHODS,))
    if row is None:
        return
    def_id = int(row[0])
    new_default, changed = _remove_aql(row[1])
    if changed:
        conn.execute('UPDATE control_parameter_defs SET default_value=? WHERE id=?',
                     (new_default, def_id))
    if not _table_exists(conn, 'control_parameter_values'):
        return
    # 与 _enable_aql_param 对称：只回滚全局值行，不改运维在该作用域上的显式覆写
    val_row = _one(
        conn,
        'SELECT id, value FROM control_parameter_values WHERE control_parameter_id=? '
        'AND org_id IS NULL AND document_type_id IS NULL '
        'AND line_type_id IS NULL AND item_group_id IS NULL ORDER BY id LIMIT 1',
        (def_id,))
    if val_row is not None:
        new_value, changed_val = _remove_aql(val_row[1])
        if changed_val:
            conn.execute('UPDATE control_parameter_values SET value=? WHERE id=?',
                         (new_value, int(val_row[0])))


def _apply(conn) -> Dict[str, Any]:
    missing = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing))
    for code, name in PERMISSIONS:
        if not _one(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, name))
    perm_rows = _rows(conn, 'SELECT code, id FROM permissions WHERE code LIKE ?',
                      ('quality_sampling_plan%',))
    found = {str(row[0]): int(row[1]) for row in perm_rows}
    missing_perm = [code for code, _name in PERMISSIONS if code not in found]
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
            print('[v648] 跳过缺失内置权限集授权: %s' % name)
            continue
        for code in codes:
            _grant(conn, set_id, found[code])
    if not _one(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (PARENT_MENU,)):
        raise RuntimeError('缺少父菜单 %s，无法挂载 AQL 抽样方案菜单' % PARENT_MENU)
    for menu in MENUS:
        _upsert_menu(conn, menu)
    param_result = _enable_aql_param(conn)
    return {'set_ids': set_ids, 'menus': len(MENUS), 'param': param_result}


def migrate_conn(conn) -> bool:
    """在已打开连接上执行 AQL 抽样方案权限/菜单/参数种子（本函数负责提交）。"""
    _apply(conn)
    conn.commit()
    return True


def verify_conn(conn) -> bool:
    return _verify_rows(conn)


def rollback_conn(conn) -> bool:
    _rollback(conn)
    conn.commit()
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v648] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v648] 完成: 权限=%d 权限集=%s 菜单=%d 参数=%s'
              % (len(PERMISSIONS), result['set_ids'], result['menus'],
                 result['param']))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v648] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _method_tokens(raw: Any) -> List[str]:
    return [part.strip().lower() for part in str(raw or '').split(',') if part.strip()]


def _verify_rows(conn) -> bool:
    ok = True
    for code, _name in PERMISSIONS:
        if not _one(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            print('[v648 verify] FAIL: 缺权限 %s' % code)
            ok = False
    for menu in MENUS:
        row = _one(
            conn,
            'SELECT parent_menu, show_in_sidebar, primary_object_type '
            'FROM menus WHERE menu_code=?', (menu['menu_code'],))
        if not row:
            print('[v648 verify] FAIL: 缺菜单 %s' % menu['menu_code'])
            ok = False
        elif str(row[0]) != PARENT_MENU or int(row[1] or 0) != 1 \
                or str(row[2]) != menu['primary_object_type']:
            print('[v648 verify] FAIL: 菜单 %s 配置不符 -> %s'
                  % (menu['menu_code'], tuple(row)))
            ok = False
    for set_name, codes in ((VIEWER_SET_NAME, VIEWER_GRANTS),
                            (EDITOR_SET_NAME, EDITOR_GRANTS)):
        set_id = _set_id(conn, set_name)
        if set_id is None:
            print('[v648 verify] FAIL: 缺权限集 %s' % set_name)
            ok = False
            continue
        for code in codes:
            row = _one(
                conn,
                'SELECT 1 FROM permission_set_permissions psp '
                'JOIN permissions p ON p.id = psp.permission_id '
                'WHERE psp.permission_set_id=? AND p.code=? AND psp.granted=1',
                (set_id, code))
            if not row:
                print('[v648 verify] FAIL: 权限集 %s 缺授权 %s' % (set_name, code))
                ok = False
    if _table_exists(conn, 'control_parameter_defs'):
        row = _one(
            conn,
            'SELECT id, default_value FROM control_parameter_defs WHERE code=? '
            'ORDER BY id LIMIT 1', (PARAM_PARAM_ENABLED_METHODS,))
        if row and AQL_METHOD not in _method_tokens(row[1]):
            print('[v648 verify] FAIL: enabled_methods 默认值未含 aql: %s' % row[1])
            ok = False
        elif row and _table_exists(conn, 'control_parameter_values'):
            val_row = _one(
                conn,
                'SELECT value FROM control_parameter_values WHERE control_parameter_id=? '
                'AND org_id IS NULL AND document_type_id IS NULL '
                'AND line_type_id IS NULL AND item_group_id IS NULL ORDER BY id LIMIT 1',
                (int(row[0]),))
            if val_row and AQL_METHOD not in _method_tokens(val_row[0]):
                print('[v648 verify] FAIL: enabled_methods 全局值未含 aql: %s' % val_row[0])
                ok = False
    return ok


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v648 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v648 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def _rollback(conn) -> None:
    for menu in MENUS:
        conn.execute('DELETE FROM menus WHERE menu_code=?', (menu['menu_code'],))
    if _table_exists(conn, 'permission_set_permissions'):
        conn.execute(
            'DELETE FROM permission_set_permissions WHERE permission_id IN '
            '(SELECT id FROM permissions WHERE code IN (%s))'
            % ', '.join(['?'] * len(PERMISSIONS)),
            tuple(code for code, _name in PERMISSIONS))
    if _table_exists(conn, 'permissions'):
        conn.execute(
            'DELETE FROM permissions WHERE code IN (%s)'
            % ', '.join(['?'] * len(PERMISSIONS)),
            tuple(code for code, _name in PERMISSIONS))
    _disable_aql_param(conn)


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v648 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        _rollback(conn)
        conn.commit()
        print('[v648 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v648 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


downgrade = rollback


if __name__ == '__main__':
    import argparse

    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v648 AQL 抽样方案权限/菜单/参数种子')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)
