# -*- coding: utf-8 -*-
"""迁移元数据种子公共 helper（PF-13）。

设计期唯一真源 = BO YAML / 生成器；迁移只消费种子声明并调用本 helper：
  · ensure_enum_types / ensure_permissions / ensure_control_params / ensure_menu
  · 对应 verify_* / delete_* 与幂等 rollback；
  · 兼容旧库缺列（按表实际列裁剪 INSERT/UPDATE 字段）。
文件名以下划线开头，不参与迁移执行与静态迁移扫描（同 _migration_schema.py）。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Sequence, Tuple

from meta.migrations._migration_schema import has_table, table_columns


def _columns(conn, table: str) -> set:
    try:
        return set(table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def ensure_enum_types(conn, enum_specs: Iterable[Tuple[str, str, Sequence[Tuple[str, str, str]]]], *,
                      enum_type_table: str = 'enum_types',
                      enum_value_table: str = 'enum_values') -> int:
    """幂等写入枚举组与枚举值；返回处理的枚举组数。"""
    specs = list(enum_specs)
    if not (has_table(conn, enum_type_table) and has_table(conn, enum_value_table)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return 0
    for enum_type_id, enum_type_name, values in specs:
        if not conn.execute(
                'SELECT 1 FROM %s WHERE id=?' % enum_type_table,
                (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, "
                "?, CURRENT_TIMESTAMP)" % enum_type_table,
                (enum_type_id, enum_type_name, enum_type_name))
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % enum_value_table, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % enum_value_table, (enum_type_id, code)).fetchone():
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % enum_value_table,
                (enum_type_id, code, name, name_en, sort_order))
    print('  + ENUM %d 组' % len(specs))
    return len(specs)


def ensure_permissions(conn, seeds: Iterable[Tuple[str, str]], *,
                       table: str = 'permissions') -> int:
    seeds = list(seeds)
    if not has_table(conn, table):
        print('  - [SKIP] permissions 不存在')
        return 0
    for code, name in seeds:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % table,
                        (code,)).fetchone():
            continue
        conn.execute('INSERT INTO %s (code, name) VALUES (?, ?)' % table,
                     (code, name))
    print('  + PERMISSION %d 条' % len(seeds))
    return len(seeds)


def ensure_control_params(conn, params: Iterable[Tuple[str, str, str, str, str]], *,
                          tenant_id: int = 1, table: str = 'control_parameter_defs') -> int:
    params = list(params)
    if not has_table(conn, table):
        print('  - [SKIP] control_parameter_defs 不存在')
        return 0
    cols = _columns(conn, table)
    for code, name, value_type, default_value, description in params:
        if conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % table,
                (tenant_id, code)).fetchone():
            continue
        row = {
            'code': code,
            'name': name,
            'domain': 'platform',
            'value_type': value_type,
            'default_value': default_value,
            'description': description,
            'status': 'active',
            'tenant_id': tenant_id,
        }
        if 'created_at' in cols:
            row['created_at'] = 'CURRENT_TIMESTAMP'
        keys = [k for k in row if k in cols]
        placeholders = ', '.join('?' if k != 'created_at' else 'CURRENT_TIMESTAMP'
                                 for k in keys)
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (table, ', '.join(keys), placeholders),
            [row[k] for k in keys if k != 'created_at'])
    print('  + CONTROL_PARAMETERS %d 条' % len(params))
    return len(params)


def ensure_menu(conn, menus: Iterable[Dict[str, Any]], *, group_code: str,
                menu_table: str = 'menus',
                menu_permission_table: str = 'menu_permissions') -> int:
    menus = list(menus)
    if not has_table(conn, menu_table):
        print('  - [SKIP] menus 不存在')
        return 0
    menu_cols = _columns(conn, menu_table)
    for row in menus:
        existing = conn.execute(
            'SELECT id FROM %s WHERE menu_code=?' % menu_table,
            (row['menu_code'],)).fetchone()
        payload = {
            'menu_code': row['menu_code'],
            'menu_name': row['menu_name'],
            'menu_path': row['menu_path'],
            'page_type': row['page_type'],
            'object_types': row.get('object_types', '[]'),
            'primary_object_type': row.get('primary_object_type'),
            'required_permissions': row['required_permissions'],
            'parent_menu': group_code,
            'icon': row.get('icon'),
            'color': row.get('color', ''),
            'description': row.get('description'),
            'sort_order': row.get('sort_order', 900),
            'is_active': 1,
            'show_in_sidebar': 1,
            'auto_generated': 0,
        }
        if existing:
            keys = [k for k in payload if k in menu_cols and k != 'menu_code']
            conn.execute(
                'UPDATE %s SET %s WHERE id=?' % (menu_table, ', '.join('%s=?' % k for k in keys)),
                [payload[k] for k in keys] + [existing[0]])
        else:
            keys = [k for k in payload if k in menu_cols]
            conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (menu_table, ', '.join(keys), ', '.join('?' for _ in keys)),
                [payload[k] for k in keys])
    if has_table(conn, menu_permission_table):
        mp_cols = _columns(conn, menu_permission_table)
        for row in menus:
            existing = conn.execute(
                'SELECT menu_code FROM %s WHERE menu_code=?' % menu_permission_table,
                (row['menu_code'],)).fetchone()
            payload = {
                'menu_code': row['menu_code'],
                'menu_name': row['menu_name'],
                'menu_path': row['menu_path'],
                'required_permissions': row['required_permissions'],
                'parent_menu': group_code,
                'icon': row.get('icon'),
                'sort_order': row.get('sort_order', 900),
                'is_active': 1,
            }
            if existing:
                keys = [k for k in payload if k in mp_cols and k != 'menu_code']
                if keys:
                    conn.execute(
                        'UPDATE %s SET %s WHERE menu_code=?'
                        % (menu_permission_table, ', '.join('%s=?' % k for k in keys)),
                        [payload[k] for k in keys] + [row['menu_code']])
            else:
                keys = [k for k in payload if k in mp_cols]
                conn.execute(
                    'INSERT INTO %s (%s) VALUES (%s)'
                    % (menu_permission_table, ', '.join(keys),
                       ', '.join('?' for _ in keys)),
                    [payload[k] for k in keys])
    print('  + MENU %d 条' % len(menus))
    return len(menus)


# ── verify ─────────────────────────────────────────────────────────────────
def verify_enum_types(conn, enum_specs: Iterable[Tuple[str, str, Sequence[Tuple[str, str, str]]]], *,
                      enum_type_table: str = 'enum_types',
                      enum_value_table: str = 'enum_values') -> List[str]:
    problems: List[str] = []
    specs = list(enum_specs)
    if not has_table(conn, enum_type_table):
        return problems
    for enum_type_id, _name, values in specs:
        if not conn.execute('SELECT 1 FROM %s WHERE id=?' % enum_type_table,
                            (enum_type_id,)).fetchone():
            problems.append('缺枚举组: %s' % enum_type_id)
            continue
        if not has_table(conn, enum_value_table):
            continue
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM %s WHERE enum_type_id=?' % enum_value_table,
            (enum_type_id,))}
        expected = {code for code, _n, _e in values}
        if not expected <= codes:
            problems.append('枚举值缺失: %s %s'
                            % (enum_type_id, sorted(expected - codes)))
    return problems


def verify_permissions(conn, codes: Iterable[str], *,
                       table: str = 'permissions') -> List[str]:
    if not has_table(conn, table):
        return []
    existing = {row[0] for row in conn.execute('SELECT code FROM %s' % table)}
    missing = [code for code in codes if code not in existing]
    return ['缺权限码: %s' % ', '.join(missing)] if missing else []


def verify_control_params(conn, params: Iterable[Tuple[str, ...]], *,
                          tenant_id: int = 1,
                          table: str = 'control_parameter_defs') -> List[str]:
    if not has_table(conn, table):
        return []
    problems: List[str] = []
    for code, *_rest in params:
        if not conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % table,
                (tenant_id, code)).fetchone():
            problems.append('缺控制参数: %s' % code)
    return problems


def verify_menu(conn, menus: Iterable[Dict[str, Any]], *, group_code: str,
                menu_table: str = 'menus',
                menu_permission_table: str = 'menu_permissions') -> List[str]:
    if not has_table(conn, menu_table):
        return []
    problems: List[str] = []
    menus = list(menus)
    for row in menus:
        menu = conn.execute(
            'SELECT parent_menu FROM %s WHERE menu_code=?' % menu_table,
            (row['menu_code'],)).fetchone()
        if not menu:
            problems.append('缺菜单: %s' % row['menu_code'])
        elif menu[0] != group_code:
            problems.append('%s 父菜单应为 %s，实为 %s'
                            % (row['menu_code'], group_code, menu[0]))
    if has_table(conn, menu_permission_table):
        for row in menus:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE menu_code=?' % menu_permission_table,
                    (row['menu_code'],)).fetchone():
                problems.append('缺菜单权限绑定: %s' % row['menu_code'])
    return problems


# ── rollback ───────────────────────────────────────────────────────────────
def delete_menu(conn, menus: Iterable[Dict[str, Any]], *,
                menu_table: str = 'menus',
                menu_permission_table: str = 'menu_permissions') -> None:
    codes = [(row['menu_code'],) for row in menus]
    if has_table(conn, menu_permission_table):
        conn.executemany('DELETE FROM %s WHERE menu_code=?' % menu_permission_table, codes)
    if has_table(conn, menu_table):
        conn.executemany('DELETE FROM %s WHERE menu_code=?' % menu_table, codes)


def delete_permissions(conn, codes: Iterable[str], *, table: str = 'permissions') -> None:
    if has_table(conn, table):
        conn.executemany('DELETE FROM %s WHERE code=?' % table,
                         [(code,) for code in codes])


def delete_control_params(conn, params: Iterable[Tuple[str, ...]], *,
                          tenant_id: int = 1, table: str = 'control_parameter_defs') -> None:
    if has_table(conn, table):
        conn.executemany(
            'DELETE FROM %s WHERE tenant_id=? AND code=?' % table,
            [(tenant_id, item[0]) for item in params])


def delete_enum_types(conn, enum_specs: Iterable[Tuple[str, str, Any]], *,
                      enum_type_table: str = 'enum_types',
                      enum_value_table: str = 'enum_values') -> None:
    if not has_table(conn, enum_type_table):
        return
    for enum_type_id, _name, _values in enum_specs:
        if has_table(conn, enum_value_table):
            conn.execute('DELETE FROM %s WHERE enum_type_id=?' % enum_value_table,
                         (enum_type_id,))
        conn.execute('DELETE FROM %s WHERE id=?' % enum_type_table,
                     (enum_type_id,))


__all__ = [
    'delete_control_params', 'delete_enum_types', 'delete_menu', 'delete_permissions',
    'ensure_control_params', 'ensure_enum_types', 'ensure_menu', 'ensure_permissions',
    'verify_control_params', 'verify_enum_types', 'verify_menu', 'verify_permissions',
]
