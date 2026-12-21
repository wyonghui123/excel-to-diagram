# ALLOW_RAW_SQL: 迁移按平台口径直写建表/ALTER/权限/菜单与默认授权，并保证幂等。
# -*- coding: utf-8 -*-
"""[SCM 销售相关主数据 P1] v625 迁移。

依据: docs/specs/spec-scm-sales-master-data-2026-12-19.md §3.3
职责:
  1. 新建表：supplier_item_infos（含租户列、唯一约束与 4 条命名索引）；
  2. ALTER：items 仅新增 purchase_uom_id（D4：不加 lead_time_days / safety_stock_qty）；
  3. 幂等回填：rate_tables.scope_bo='purchase_order' 且 supplier_party_id 为空时
     以 party_id 回填（D2，前向修复，rollback 不回滚数据）；
  4. 菜单 1 个（supplier-item-info-list）、权限码 4 个、admin（及存在的采购经理）默认授权；
  5. 不预置业务数据（不播种 supplier_item_info 行）。
幂等: CREATE TABLE IF NOT EXISTS；列按列探测跳过；回填可重复执行；菜单/权限/授权按业务键判重。
回滚边界: 删除菜单/授权/权限/items 扩展列/新表；不删除既有价目表数据（回填为前向修复）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
)
from meta.migrations._seed_helper import (
    delete_menu,
    delete_permissions,
    ensure_menu,
    ensure_permissions,
    verify_menu,
    verify_permissions,
)

GROUP_CODE = 'procurement'
SEED_TS = '2026-12-19 00:00:00'

NEW_TABLES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ('supplier_item_infos', """
CREATE TABLE IF NOT EXISTS supplier_item_infos (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(64) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    item_id INTEGER NOT NULL,
    purchase_org_id INTEGER,
    purchase_uom_id INTEGER,
    lead_time_days INTEGER,
    min_order_qty REAL,
    order_multiple REAL,
    rate_table_id INTEGER,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_item_infos_code '
        'ON supplier_item_infos(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_supplier_item '
        'ON supplier_item_infos(supplier_party_id, item_id)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_item '
        'ON supplier_item_infos(item_id)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_status '
        'ON supplier_item_infos(status)',
    )),
)

#: 扩展列（表 → [(列定义 SQL, 列名)]）；D4：items 仅 1 列
EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'items': (
        ('purchase_uom_id INTEGER', 'purchase_uom_id'),
    ),
}

#: 新表必须存在的核心列（verify 用）
_REQUIRED_TABLE_COLUMNS: Tuple[str, ...] = (
    'id', 'code', 'supplier_party_id', 'supplier_account_id', 'item_id',
    'purchase_org_id', 'purchase_uom_id', 'lead_time_days', 'min_order_qty',
    'order_multiple', 'rate_table_id', 'valid_from', 'valid_to', 'status',
    'description', 'created_at', 'updated_at', 'tenant_id',
)

#: 新表必须存在的命名索引
_REQUIRED_INDEXES: Tuple[str, ...] = (
    'uq_supplier_item_infos_code',
    'idx_supplier_item_infos_supplier_item',
    'idx_supplier_item_infos_item',
    'idx_supplier_item_infos_status',
)

#: D4 分层守卫：这些多作用域计划参数不得落 items 物理列
_FORBIDDEN_ITEM_COLUMNS: Tuple[str, ...] = (
    'safety_stock_qty', 'lead_time_days',
)

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'supplier-item-info-list',
        'menu_name': '供应商物料信息',
        'menu_path': '/supplier-item-infos',
        'page_type': 'object_list',
        'object_types': json.dumps(['supplier_item_info'], ensure_ascii=False),
        'primary_object_type': 'supplier_item_info',
        'required_permissions': json.dumps(['supplier_item_info:read']),
        'icon': 'List',
        'color': '#409EFF',
        'description': '供应商-物料采购信息记录（采购单位/提前期/起订量/有效期）',
        'sort_order': 74,
    },
)

PERMISSION_SEEDS: Tuple[Tuple[str, str], ...] = (
    ('supplier_item_info:read', '查看供应商物料信息'),
    ('supplier_item_info:create', '新建供应商物料信息'),
    ('supplier_item_info:update', '编辑供应商物料信息'),
    ('supplier_item_info:delete', '删除供应商物料信息'),
)

ALL_CODES = tuple(code for code, _name in PERMISSION_SEEDS)
ROLE_GRANTS: Dict[str, Tuple[str, ...]] = {
    'admin': ALL_CODES,
    'purchase_manager': ALL_CODES,
}
MENU_GRANT_ROLES = tuple(ROLE_GRANTS.keys())


def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> set:
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _insert_row(conn, table: str, row: Dict[str, Any]) -> None:
    cols = _columns(conn, table)
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)'
        % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])


# ---------------------------------------------------------------------------
# 1. 表 / 列 / 回填
# ---------------------------------------------------------------------------

def _create_tables(conn: sqlite3.Connection) -> None:
    for table, ddl, indexes in NEW_TABLES:
        conn.execute(_ms_ddl(ddl))
        for sql in indexes:
            conn.execute(sql)
        print('  + TABLE %s' % table)


def _extend_columns(conn: sqlite3.Connection) -> List[str]:
    added: List[str] = []
    for table, columns in EXTEND_COLUMNS.items():
        if not _has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for ddl, name in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, ddl))
            print('  + ALTER TABLE %s ADD COLUMN %s' % (table, name))
            added.append('%s.%s' % (table, name))
    return added


def _backfill_rate_table_supplier(conn: sqlite3.Connection) -> int:
    """D2 幂等回填：采购价目表 scope_bo='purchase_order' 且 supplier_party_id 空时以 party_id 回填。"""
    if not _has_table(conn, 'rate_tables'):
        return 0
    cols = _columns(conn, 'rate_tables')
    if not {'scope_bo', 'supplier_party_id', 'party_id'} <= cols:
        return 0
    cur = conn.execute(
        "UPDATE rate_tables SET supplier_party_id = party_id "
        "WHERE scope_bo = 'purchase_order' "
        "AND supplier_party_id IS NULL AND party_id IS NOT NULL")
    filled = cur.rowcount or 0
    if filled:
        print('  + BACKFILL rate_tables.supplier_party_id: %d 行' % filled)
    return filled


# ---------------------------------------------------------------------------
# 2. 权限 / 默认授权
# ---------------------------------------------------------------------------

def _resolve_set_ids(conn) -> Dict[str, int]:
    if not _has_table(conn, 'permission_sets'):
        return {}
    result: Dict[str, int] = {}
    for code in ROLE_GRANTS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code = ?', (code,)).fetchone()
        if row:
            result[code] = int(row[0])
    return result


def _grant_permissions(conn, set_id: int, codes: Sequence[str]) -> int:
    if not (_has_table(conn, 'permissions')
            and _has_table(conn, 'permission_set_permissions')):
        return 0
    cols = _columns(conn, 'permission_set_permissions')
    granted = 0
    for code in codes:
        perm = conn.execute(
            'SELECT id FROM permissions WHERE code = ?', (code,)).fetchone()
        if not perm:
            continue
        existing = conn.execute(
            'SELECT id FROM permission_set_permissions '
            'WHERE permission_set_id = ? AND permission_id = ?',
            (set_id, perm[0])).fetchone()
        if existing:
            if 'granted' in cols:
                conn.execute(
                    'UPDATE permission_set_permissions SET granted = 1 WHERE id = ?',
                    (existing[0],))
            continue
        _insert_row(conn, 'permission_set_permissions', {
            'permission_set_id': set_id,
            'permission_id': perm[0],
            'granted': 1,
            'created_at': SEED_TS,
        })
        granted += 1
    return granted


def _grant_menus(conn, set_id: int, menu_codes: Sequence[str]) -> int:
    if not _has_table(conn, 'permission_set_menu_permissions'):
        return 0
    granted = 0
    for code in menu_codes:
        existing = conn.execute(
            'SELECT 1 FROM permission_set_menu_permissions '
            'WHERE permission_set_id = ? AND menu_code = ?',
            (set_id, code)).fetchone()
        if existing:
            continue
        _insert_row(conn, 'permission_set_menu_permissions', {
            'permission_set_id': set_id,
            'menu_code': code,
            'created_at': SEED_TS,
        })
        granted += 1
    return granted


def _do_grants(conn) -> int:
    total = 0
    menu_codes = tuple(row['menu_code'] for row in MENUS)
    for role_code, set_id in _resolve_set_ids(conn).items():
        total += _grant_permissions(conn, set_id, ROLE_GRANTS[role_code])
        if role_code in MENU_GRANT_ROLES:
            total += _grant_menus(conn, set_id, menu_codes)
    return total


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def migrate_conn(conn: sqlite3.Connection) -> bool:
    _create_tables(conn)
    _extend_columns(conn)
    _backfill_rate_table_supplier(conn)
    ensure_permissions(conn, PERMISSION_SEEDS)
    ensure_menu(conn, MENUS, group_code=GROUP_CODE)
    _do_grants(conn)
    return True


def requires_tables() -> list:
    return ['items', 'rate_tables', 'permissions', 'permission_sets',
            'permission_set_permissions', 'permission_set_menu_permissions',
            'menus']


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v625] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v625] 开始: SCM 销售相关主数据 P1（供应商物料信息 + items 采购单位）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v625] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v625 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        for table, _ddl, _indexes in NEW_TABLES:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            cols = _columns(conn, table)
            for name in _REQUIRED_TABLE_COLUMNS:
                if name not in cols:
                    problems.append('缺列: %s.%s' % (table, name))
            indexes = set(_ms_index_names(conn, table))
            for index_name in _REQUIRED_INDEXES:
                if index_name not in indexes:
                    problems.append('缺索引: %s' % index_name)

        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name not in existing:
                    problems.append('缺扩展列: %s.%s' % (table, name))
        if _has_table(conn, 'items'):
            item_cols = _columns(conn, 'items')
            for name in _FORBIDDEN_ITEM_COLUMNS:
                if name in item_cols:
                    problems.append('违反 D4 分层: items 不应有列 %s' % name)

        problems.extend(verify_menu(conn, MENUS, group_code=GROUP_CODE))
        problems.extend(verify_permissions(conn, ALL_CODES))
        set_ids = _resolve_set_ids(conn)
        if 'admin' not in set_ids:
            print('[v625 verify] [warn] 未找到系统管理员权限集 admin，跳过默认授权校验')
        elif _has_table(conn, 'permission_set_permissions'):
            for code in ALL_CODES:
                perm = conn.execute(
                    'SELECT id FROM permissions WHERE code = ?', (code,)).fetchone()
                if not perm:
                    continue
                grant = conn.execute(
                    'SELECT 1 FROM permission_set_permissions '
                    'WHERE permission_set_id = ? AND permission_id = ?',
                    (set_ids['admin'], perm[0])).fetchone()
                if not grant:
                    problems.append('admin 未授权: %s' % code)
        if problems:
            print('[v625 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v625 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v625 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        delete_menu(conn, MENUS)
        if _has_table(conn, 'permission_set_permissions'):
            marks = ', '.join('?' for _ in ALL_CODES)
            conn.execute(
                'DELETE FROM permission_set_permissions WHERE permission_id IN '
                '(SELECT id FROM permissions WHERE code IN (%s))' % marks, ALL_CODES)
        if _has_table(conn, 'permission_set_menu_permissions'):
            codes = [row['menu_code'] for row in MENUS]
            marks = ', '.join('?' for _ in codes)
            conn.execute(
                'DELETE FROM permission_set_menu_permissions WHERE menu_code IN (%s)'
                % marks, codes)
        delete_permissions(conn, ALL_CODES)
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name in existing:
                    try:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
                    except sqlite3.OperationalError:
                        pass
        for table, _ddl, _indexes in NEW_TABLES:
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        conn.commit()
        print('[v625 rollback] 已回滚')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
