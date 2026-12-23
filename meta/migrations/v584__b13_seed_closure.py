# -*- coding: utf-8 -*-
"""v584 —— B13 全新库种子完备性收口（spec-domain-rule-config-completion §7.2）。

全新库走标准迁移链后仍缺的种子（幂等，缺表跳过）：
  1. bo_seed_requirements 要求但任意迁移未播种的权限码（19 条）；
  2. YAML seeds.menus 声明但未播种的菜单（4 条：寄售消耗 / 客户寄售消耗 /
     客户寄售地点 / 商品门店可售）。
"""
import json
import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v584__b13_seed_closure'

_BASELINE_SEED_SETS = None


def _baseline_seed_sets():
    """基线 equiv-20261216 的种子闭包集合；v586+ 新声明由专用迁移播种。"""
    global _BASELINE_SEED_SETS
    if _BASELINE_SEED_SETS is not None:
        return _BASELINE_SEED_SETS
    manifest = (Path(__file__).resolve().parents[1] / 'config'
                / 'seed_closure_baseline_20261216.json')
    try:
        data = json.loads(manifest.read_text(encoding='utf-8'))
        perms = set(data.get('permissions') or ())
        menus = set(data.get('menus') or ())
    except (OSError, ValueError):
        perms, menus = set(), set()
    _BASELINE_SEED_SETS = (perms, menus)
    return _BASELINE_SEED_SETS

MENU_NAMES = {
    'consignment_consumption-list': '供应商寄售消耗',
    'customer_consignment_consumption-list': '客户寄售消耗单',
    'customer_consignment_site-list': '客户寄售地点',
    'item_listing-list': '商品门店可售',
}


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _insert_row(conn, table, columns, values):
    insert_cols = [c for c in values if c in columns]
    conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
        [values[c] for c in insert_cols])


def _seed_required_permissions(conn):
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] permissions 表不存在')
        return
    from meta.core.bo_completeness import BO_SEED_REQUIREMENTS
    from meta.core.seed_declaration import load_declarations
    columns = _columns(conn, 'permissions')
    codes = []
    for bo, req in BO_SEED_REQUIREMENTS.items():
        for code in req.get('permissions') or ():
            codes.append((bo, code))
    for bo, declaration in load_declarations().items():
        for menu in declaration.menus or ():
            for code in menu.get('required_permissions') or ():
                codes.append((bo, code))
    inserted = 0
    seen = set()
    baseline_perms, _baseline_menus = _baseline_seed_sets()
    for bo, code in codes:
        if code in seen:
            continue
        seen.add(code)
        if baseline_perms and code not in baseline_perms:
            continue
        if conn.execute(
                'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
            continue
        action = code.split(':', 1)[1] if ':' in code else code
        _insert_row(conn, 'permissions', columns, {
            'code': code,
            'name': '%s %s' % (bo, action),
            'resource_type': code.split(':', 1)[0],
            'action': action,
            'scope': 'all',
        })
        inserted += 1
    print('  + INSERT 必备权限 %d 条' % inserted)


def _jsonable(value, default):
    if value is None:
        value = default
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def _seed_declared_menus(conn):
    if not _table_exists(conn, 'menus'):
        print('  - [SKIP] menus 表不存在')
        return
    from meta.core.seed_declaration import load_declarations
    columns = _columns(conn, 'menus')
    inserted = 0
    _baseline_perms, baseline_menus = _baseline_seed_sets()
    for bo, declaration in load_declarations().items():
        for menu in declaration.menus or ():
            code = menu.get('menu_code') or (bo + '-list')
            if baseline_menus and code not in baseline_menus:
                continue
            if conn.execute(
                    'SELECT 1 FROM menus WHERE menu_code=?', (code,)).fetchone():
                continue
            _insert_row(conn, 'menus', columns, {
                'menu_code': code,
                'menu_name': (menu.get('menu_name')
                              or MENU_NAMES.get(code) or bo),
                'menu_path': menu.get('menu_path') or ('/' + bo.replace('_', '-')),
                'page_type': menu.get('page_type') or 'object_list',
                'object_types': _jsonable(menu.get('object_types'), [bo]),
                'primary_object_type': menu.get('primary_object_type') or bo,
                'bo_bindings': _jsonable(menu.get('bo_bindings'), [{
                    'bo_id': bo,
                    'role': 'primary',
                    'include_actions': ['create', 'read', 'update', 'delete', 'list'],
                }]),
                'required_permissions': _jsonable(
                    menu.get('required_permissions'), []),
                'required_any_permission': int(
                    menu.get('required_any_permission') or 0),
                'data_permission_hint': _jsonable(
                    menu.get('data_permission_hint'), None),
                'page_config': _jsonable(menu.get('page_config'), None),
                'parent_menu': menu.get('parent_menu'),
                'icon': menu.get('icon'),
                'color': menu.get('color'),
                'description': menu.get('description'),
                'sort_order': menu.get('sort_order') or 900,
                'is_active': 1,
                'show_in_sidebar': int(menu.get('show_in_sidebar', 1)),
                'auto_generated': int(menu.get('auto_generated', 1)),
            })
            inserted += 1
    print('  + INSERT YAML 声明菜单 %d 条' % inserted)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v584] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v584] 开始: B13 全新库种子收口')
        conn.execute('BEGIN IMMEDIATE')
        _seed_required_permissions(conn)
        _seed_declared_menus(conn)
        conn.commit()
        print('[v584] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v584] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v584 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        from meta.core.bo_completeness import BO_SEED_REQUIREMENTS
        missing = []
        for req in BO_SEED_REQUIREMENTS.values():
            for code in req.get('permissions') or ():
                if not conn.execute(
                        'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                    missing.append(code)
        from meta.core.seed_declaration import load_declarations
        missing_menus = []
        for bo, declaration in load_declarations().items():
            for menu in declaration.menus or ():
                code = menu.get('menu_code') or (bo + '-list')
                if not conn.execute(
                        'SELECT 1 FROM menus WHERE menu_code=?', (code,)).fetchone():
                    missing_menus.append(code)
                for perm in menu.get('required_permissions') or ():
                    if not conn.execute(
                            'SELECT 1 FROM permissions WHERE code=?',
                            (perm,)).fetchone():
                        missing.append(perm)
        if missing:
            print('[v584 verify] FAIL: 缺权限 %s' % missing)
            return False
        if missing_menus:
            print('[v584 verify] FAIL: 缺菜单 %s' % missing_menus)
            return False
        print('[v584 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    print('[v584 rollback] 种子幂等，不回删')
    return True


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
