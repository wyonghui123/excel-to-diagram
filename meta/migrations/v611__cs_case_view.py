# -*- coding: utf-8 -*-
"""v611：客服工作台查询投影视图 cs_case_view + 菜单 / 权限种子。

依据 docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
  §7.1 查询投影 / §7.2 工作台列表 / §9 T7

内容:
  ① 按声明重建只读视图 `cs_case_view`（meta/schemas/cs_case_view.yaml，
     object_type: view；不落物理读模型表、不双写，派生列查询时计算）。
  ② 播种权限 `cs_workbench:view`（菜单与读模型授权使用）。
  ③ 播种菜单 `cs_workbench`（object_list → cs_case_view，路径 /cs/workbench；
     skip_auto_menu，显式登记，随 menu_layering 归 sales 分组）。

幂等: 视图 SQL 一致时 SKIP；权限 / 菜单已存在时 SKIP；重复执行安全。
回滚: 删除视图、菜单与权限种子（不触碰任何事实表）。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    has_view as _ms_has_view,
    table_columns as _ms_table_columns,
    view_sql as _ms_view_sql,
)

MIGRATION_NAME = 'v611__cs_case_view'

VIEW_OBJECT_ID = 'cs_case_view'
VIEW_NAME = 'cs_case_view'
PERMISSION_TABLE = 'permissions'
MENU_TABLE = 'menus'

TENANT_ID = 1

PERMISSIONS = (
    ('cs_workbench:view', '客服工作台查看'),
)

MENU_SEED = {
    'menu_code': 'cs_workbench',
    'menu_name': '客服工作台',
    'menu_path': '/cs/workbench',
    'page_type': 'object_list',
    'object_types': ['cs_case_view'],
    'primary_object_type': 'cs_case_view',
    'required_permissions': ['cs_workbench:view'],
    'required_any_permission': 0,
    'page_config': {'page_title': '客服工作台'},
    'parent_menu': 'sales',
    'icon': 'Service',
    'color': '#409EFF',
    'description': '客服工作台：售后 / 客服工单队列与只读详情（投影 cs_case_view）',
    'sort_order': 60,
}


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _view_sql() -> str:
    """从声明生成 CREATE VIEW（不手抄 SQL）。"""
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'id', None) == VIEW_OBJECT_ID:
            return SchemaGenerator('sqlite').generate_create_table(obj)
    raise RuntimeError('声明缺对象: %s' % VIEW_OBJECT_ID)


def _normalize(sql: str) -> str:
    return ' '.join(sql.replace('IF NOT EXISTS', '').split()).strip()


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _has_view(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_view(conn, name)


def _columns(conn: sqlite3.Connection, table: str):
    return set(_ms_table_columns(conn, table))


def _current_view_sql(conn: sqlite3.Connection) -> str:
    return _ms_view_sql(conn, VIEW_NAME)


def _ensure_view(conn: sqlite3.Connection, create_sql: str) -> bool:
    current = _current_view_sql(conn)
    if current and _normalize(current) == _normalize(create_sql):
        return False
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    conn.execute(create_sql)
    return True


def _seed_permissions(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, PERMISSION_TABLE):
        return 0
    cols = _columns(conn, PERMISSION_TABLE)
    inserted = 0
    for code, name in PERMISSIONS:
        if conn.execute(
                'SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                (code,)).fetchone():
            continue
        row = {'code': code, 'name': name}
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(keys),
               ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _seed_menu(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, MENU_TABLE):
        return 0
    menu = MENU_SEED
    if conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                    (menu['menu_code'],)).fetchone():
        return 0
    cols = _columns(conn, MENU_TABLE)
    import json

    def dumps_json(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)

    row = {
        'menu_code': menu['menu_code'],
        'menu_name': menu['menu_name'],
        'menu_path': menu['menu_path'],
        'page_type': menu['page_type'],
        'object_types': dumps_json(menu['object_types']),
        'primary_object_type': menu['primary_object_type'],
        'bo_bindings': dumps_json([]),
        'required_permissions': dumps_json(menu['required_permissions']),
        'required_any_permission': menu['required_any_permission'],
        'page_config': dumps_json(menu['page_config']),
        'parent_menu': menu['parent_menu'],
        'icon': menu['icon'],
        'color': menu['color'],
        'description': menu['description'],
        'sort_order': menu['sort_order'],
        'is_active': 1,
        'show_in_sidebar': 1,
        'auto_generated': 0,
    }
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO menus (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])
    return 1


def migrate_conn(conn: sqlite3.Connection, create_sql: str = None) -> bool:
    # PG 基线已包含视图定义；兼容层隔离 schema 尚未建视图时仍需补建。
    if getattr(conn, 'is_pg_shim', False) and _has_view(conn, VIEW_NAME):
        view_changed = False
    else:
        sql = create_sql if create_sql is not None else _view_sql()
        view_changed = _ensure_view(conn, sql)
    perms = _seed_permissions(conn)
    menus = _seed_menu(conn)
    print('  - view %s: %s; permissions=+%d menus=+%d'
          % (VIEW_NAME, 'REBUILD' if view_changed else 'SKIP', perms, menus))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    """执行迁移；返回是否成功。skip_backup 保留签名兼容 MigrationRunner。"""
    path = Path(db_path)
    if not path.exists():
        print('[v611] DB 不存在: %s' % path)
        return False
    try:
        create_sql = _view_sql()
    except Exception as exc:  # noqa: BLE001
        print('[v611] 生成视图 SQL 失败: %s' % exc)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v611] 开始: 客服工作台查询投影 cs_case_view')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn, create_sql)
        conn.commit()
        print('[v611] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    view_sql = _current_view_sql(conn)
    if not view_sql:
        problems.append('缺视图 %s' % VIEW_NAME)
    elif 'tenant_id' not in view_sql:
        problems.append('视图 %s 缺 tenant_id' % VIEW_NAME)
    if _has_table(conn, VIEW_NAME):
        problems.append('不该存在物理读模型表 %s' % VIEW_NAME)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _name in PERMISSIONS:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                    (code,)).fetchone():
                problems.append('缺权限: %s' % code)
    if _has_table(conn, MENU_TABLE):
        if not conn.execute(
                'SELECT 1 FROM menus WHERE menu_code = ?',
                (MENU_SEED['menu_code'],)).fetchone():
            problems.append('缺菜单: %s' % MENU_SEED['menu_code'])
    if problems:
        print('[v611 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v611 verify] OK: cs_case_view 视图 + cs_workbench 菜单 + 权限')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v611 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上回滚（事务由调用方控制）。"""
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    if _has_table(conn, MENU_TABLE):
        conn.execute('DELETE FROM menus WHERE menu_code = ?',
                     (MENU_SEED['menu_code'],))
    if _has_table(conn, PERMISSION_TABLE):
        for code, _name in PERMISSIONS:
            conn.execute(
                'DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                (code,))
    print('[v611 rollback] 已回滚 cs_case_view 视图 / 菜单 / 权限')
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v611 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
