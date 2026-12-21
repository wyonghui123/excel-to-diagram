# -*- coding: utf-8 -*-
"""v581 —— B5 种子完备性收口（spec-domain-rule-config-completion §7.3）。

补齐 bo_completeness 报错的缺失种子（幂等，缺表跳过）：
  1. retail_return 的 8 个权限码（v575 漏播/存量库缺失）；
  2. supplier_negotiation 的 supplier-sourcing 菜单（v339 因 menus 表顺序漏播）；
  3. 防空：编号序列 WORK_PLAN_NO / 其余 B3 序列由 v580 负责，此处不重复。
"""
import json
import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v581__b5_seed_closure'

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

RETAIL_PERMISSIONS = (
    ('retail:create_return', '创建退货单', 'retail'),
    ('retail:submit_return', '提交退货审批', 'retail'),
    ('retail:approve_return', '审批退货单', 'retail'),
    ('retail:post_return', '过账退货单', 'retail'),
    ('retail:reverse_return', '冲正退货单', 'retail'),
    ('retail:return_cross_store', '跨店退货', 'retail'),
    ('retail:override_return_tender', '指定退款方式', 'retail'),
    ('retail:return_nonreturnable', '不可退商品退货', 'retail'),
)

SUPPLIER_SOURCING_MENU = {
    'menu_code': 'supplier-sourcing',
    'menu_name': '供应商寻源',
    'menu_path': '/supplier-negotiations',
    'page_type': 'object_list',
    'primary_object_type': 'supplier_negotiation',
    'object_types': ['supplier_negotiation'],
    'bo_bindings': [{
        'bo_id': 'supplier_negotiation',
        'role': 'primary',
        'include_actions': ['create', 'read', 'update', 'delete', 'list'],
    }],
    'required_permissions': [
        'supplier_negotiation:read',
        'supplier_negotiation:create',
        'supplier_negotiation:update',
        'supplier_negotiation:delete',
    ],
    'parent_menu': 'procurement',
    'icon': 'Files',
    'color': '#10b981',
    'description': '供应商寻源：询价 / 报价 / 比价 / 授标',
    'sort_order': 40,
    'show_in_sidebar': 1,
    'auto_generated': 0,
}


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _seed_permissions(conn):
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] permissions 表不存在')
        return
    columns = _columns(conn, 'permissions')
    for code, name, resource_type in RETAIL_PERMISSIONS:
        exists = conn.execute(
            'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone()
        if exists:
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name,
                  'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO permissions (%s) VALUES (%s)' % (
                ', '.join(insert_cols),
                ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def _seed_declared_permissions(conn):
    """按 YAML seeds.permissions 补齐仍缺失的权限码（数据驱动、幂等）。"""
    if not _table_exists(conn, 'permissions'):
        return
    try:
        from meta.core.seed_declaration import load_declarations
        declarations = load_declarations()
    except Exception as exc:  # noqa: BLE001 - 声明不可读时只保留静态种子
        print('  - [WARN] 读取 seeds 声明失败: %s' % exc)
        return
    columns = _columns(conn, 'permissions')
    inserted = 0
    baseline_perms, _baseline_menus = _baseline_seed_sets()
    for declaration in declarations.values():
        for code in declaration.permissions or ():
            if baseline_perms and code not in baseline_perms:
                continue
            if conn.execute(
                    'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                continue
            values = {'code': code, 'name': code,
                      'resource_type': code.split(':', 1)[0],
                      'action': code.split(':', 1)[1] if ':' in code else code}
            insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                           if c in columns]
            conn.execute(
                'INSERT INTO permissions (%s) VALUES (%s)' % (
                    ', '.join(insert_cols),
                    ', '.join('?' for _ in insert_cols)),
                [values[c] for c in insert_cols])
            inserted += 1
    if inserted:
        print('  + INSERT YAML 声明缺失权限 %d 条' % inserted)


def _fix_vendor_invoice_default_type(conn):
    """VENDOR_INVOICE 头类型补默认行类型（VI_LINE_GOODS）。"""
    if not _table_exists(conn, 'type_definitions'):
        return
    row = conn.execute(
        "SELECT id FROM type_definitions WHERE scope_bo='vendor_invoice' "
        "AND level='header' AND code='VENDOR_INVOICE'").fetchone()
    if not row:
        return
    line = conn.execute(
        "SELECT id FROM type_definitions WHERE scope_bo='vendor_invoice' "
        "AND level='line' ORDER BY id LIMIT 1").fetchone()
    if not line:
        return
    conn.execute(
        'UPDATE type_definitions SET default_type_id=? '
        'WHERE id=? AND (default_type_id IS NULL OR default_type_id=0)',
        (line[0], row[0]))
    print('  ~ UPDATE type_definitions default_type_id vendor_invoice')


def _seed_supplier_menu(conn):
    if not _table_exists(conn, 'menus'):
        print('  - [SKIP] menus 表不存在')
        return
    menu = SUPPLIER_SOURCING_MENU
    exists = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (menu['menu_code'],)).fetchone()
    if exists:
        print('  - [SKIP] 菜单 %s' % menu['menu_code'])
        return
    conn.execute(
        'INSERT OR IGNORE INTO menus (menu_code, menu_name, menu_path, '
        'page_type, object_types, primary_object_type, bo_bindings, '
        'required_permissions, required_any_permission, data_permission_hint, '
        'page_config, parent_menu, icon, color, description, sort_order, '
        'is_active, show_in_sidebar, auto_generated) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (menu['menu_code'], menu['menu_name'], menu['menu_path'],
         menu['page_type'],
         json.dumps(menu['object_types'], ensure_ascii=False),
         menu['primary_object_type'],
         json.dumps(menu['bo_bindings'], ensure_ascii=False),
         json.dumps(menu['required_permissions'], ensure_ascii=False),
         0, json.dumps({}, ensure_ascii=False),
         json.dumps({}, ensure_ascii=False),
         menu['parent_menu'], menu['icon'], menu['color'],
         menu['description'], menu['sort_order'], 1,
         menu['show_in_sidebar'], menu['auto_generated']))
    print('  + INSERT 菜单 %s' % menu['menu_code'])


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v581] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v581] 开始: B5 种子完备性收口')
        conn.execute('BEGIN IMMEDIATE')
        _seed_permissions(conn)
        _seed_supplier_menu(conn)
        _seed_declared_permissions(conn)
        _fix_vendor_invoice_default_type(conn)
        conn.commit()
        print('[v581] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v581] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v581 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        missing = [code for code, _name, _rt in RETAIL_PERMISSIONS
                   if not conn.execute(
                       'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone()]
        if missing:
            print('[v581 verify] FAIL: 缺权限 %s' % missing)
            return False
        if not conn.execute(
                'SELECT 1 FROM menus WHERE menu_code=?',
                (SUPPLIER_SOURCING_MENU['menu_code'],)).fetchone():
            print('[v581 verify] FAIL: 缺菜单 supplier-sourcing')
            return False
        print('[v581 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for code, _name, _rt in RETAIL_PERMISSIONS:
            conn.execute('DELETE FROM permissions WHERE code=?', (code,))
        conn.execute('DELETE FROM menus WHERE menu_code=?',
                     (SUPPLIER_SOURCING_MENU['menu_code'],))
        conn.commit()
        print('[v581 rollback] 已删除 B5 补充种子')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v581 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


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
