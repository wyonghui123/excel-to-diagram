# -*- coding: utf-8 -*-
"""[v413 2026-11-30] GR/IR 期间暂估：批次表 + 明细表 + 菜单权限

依据:
  docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §13.8 / §11.6

范围:
  1. grir_accrual_runs：期间批次头（period_code + org_id + currency_code 唯一）
  2. grir_accrual_lines：快照明细（qty/price/amount 均为视图快照，不二次取数）
  3. 权限 grir_accrual:read|generate|post|reverse + 菜单 grir-accrual
     （page_type=object_list，primary_object_type=grir_accrual_run）
  4. 菜单由 migration 维护 ⇒ 已登记 meta/scripts/init_menu_permissions.py
     的 MIGRATION_OWNED_MENUS，否则启动时会被当作 stale 物理删除。

非目标:
  - 科目映射（V-8 已决：accrual_account_id 写 NULL）；
  - 总账分录落表（平台无总账表，分录仅随 post 动作返回）。

回滚:
  物理删除两张表（迁移前不存在）；菜单退役 + 清理 menu_permissions /
  授权行，不物理删菜单、不删权限码（避免历史授权审计断链）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v413__grir_accrual_run'

RUNS_TABLE = 'grir_accrual_runs'
LINES_TABLE = 'grir_accrual_lines'

RUNS_DDL = f"""
CREATE TABLE IF NOT EXISTS {RUNS_TABLE} (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    run_no         VARCHAR(64) NOT NULL,
    period_code    VARCHAR(7)  NOT NULL,
    org_id         INTEGER     NOT NULL,
    currency_code  VARCHAR(8)  NOT NULL DEFAULT 'CNY',
    as_of          DATE        NOT NULL,
    status         VARCHAR(16) NOT NULL DEFAULT 'draft',
    posted_at      DATETIME,
    created_at     DATETIME,
    updated_at     DATETIME,
    created_by     VARCHAR(64),
    updated_by     VARCHAR(64),
    tenant_id      INTEGER     NOT NULL DEFAULT 1
)
"""

LINES_DDL = f"""
CREATE TABLE IF NOT EXISTS {LINES_TABLE} (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                INTEGER NOT NULL,
    line_no               INTEGER NOT NULL,
    source_object         VARCHAR(64) NOT NULL,
    source_line_id        INTEGER NOT NULL,
    supplier_account_id   INTEGER,
    item_id               INTEGER,
    uom_id                INTEGER,
    qty_snapshot          NUMERIC(18,6) NOT NULL DEFAULT 0,
    price_snapshot        NUMERIC(18,8),
    amount_snapshot       NUMERIC(18,4) NOT NULL DEFAULT 0,
    posting_date          DATE,
    accrual_account_id    INTEGER,
    reversed_by_line_id   INTEGER,
    created_at            DATETIME,
    updated_at            DATETIME
)
"""

INDEXES = (
    f'CREATE UNIQUE INDEX IF NOT EXISTS uidx_grir_accrual_run_period '
    f'ON {RUNS_TABLE} (period_code, org_id, currency_code)',
    f'CREATE INDEX IF NOT EXISTS idx_grir_accrual_run_status '
    f'ON {RUNS_TABLE} (status)',
    f'CREATE INDEX IF NOT EXISTS idx_grir_accrual_run_tenant '
    f'ON {RUNS_TABLE} (tenant_id)',
    f'CREATE INDEX IF NOT EXISTS idx_grir_accrual_line_run '
    f'ON {LINES_TABLE} (run_id)',
    f'CREATE INDEX IF NOT EXISTS idx_grir_accrual_line_reversed_by '
    f'ON {LINES_TABLE} (reversed_by_line_id)',
)

PERMISSIONS = (
    ('grir_accrual:read', 'GR/IR 期间暂估查看', 'grir_accrual', 'read'),
    ('grir_accrual:generate', 'GR/IR 期间暂估生成', 'grir_accrual', 'generate'),
    ('grir_accrual:post', 'GR/IR 期间暂估过账', 'grir_accrual', 'post'),
    ('grir_accrual:reverse', 'GR/IR 期间暂估冲回', 'grir_accrual', 'reverse'),
)

GRANT_TO_SETS = ('admin',)

MENU = {
    'menu_code': 'grir-accrual',
    'menu_name': 'GR/IR 期间暂估',
    'menu_path': '/purchase/grir-accrual',
    'parent_menu': 'procurement',
    'icon': 'Scale',
    'color': '#f59e0b',
    'sort_order': 91,
    'description': '按期间生成收货未开票暂估批次，期末过账、次期红冲（视图快照为唯一取数口径）',
    'required_permissions': ['grir_accrual:read'],
    'bo_id': 'grir_accrual_run',
}

DATA_PERMISSION_HINT = {
    'resource_types': [],
    'message': '暂估批次随供应商档案继承数据权限（只读派生视图）',
}

MENU_BO_BINDINGS = [{
    'bo_id': MENU['bo_id'],
    'role': 'primary',
    'include_actions': ['create', 'read', 'update', 'delete', 'list'],
}]


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _do_tables(conn: sqlite3.Connection) -> None:
    conn.execute(RUNS_DDL)
    print('  - [OK] 表 %s' % RUNS_TABLE)
    conn.execute(LINES_DDL)
    print('  - [OK] 表 %s' % LINES_TABLE)
    for ddl in INDEXES:
        conn.execute(ddl)
    print('  - [OK] 索引 %d 个' % len(INDEXES))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - permissions 表不存在, 跳过权限写入')
        return
    created = 0
    for code, name, resource_type, action in PERMISSIONS:
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        if cur.rowcount:
            created += 1
            print('  - [NEW] 权限 %s' % code)
    print('  - [SUMMARY] permissions: +%s' % created)


def _do_grants(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'permissions')
            and _table_exists(conn, 'permission_sets')
            and _table_exists(conn, 'permission_set_permissions')):
        print('  - 权限集相关表缺失, 跳过授权')
        return
    cols = {row[1] for row in
            conn.execute('PRAGMA table_info(permission_set_permissions)')}
    id_col = ('permission_set_id' if 'permission_set_id' in cols
              else 'role_id' if 'role_id' in cols else '')
    if not id_col:
        return
    has_code_col = 'permission_code' in cols
    granted = 0
    for set_code in GRANT_TO_SETS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code=? AND is_active=1',
            (set_code,)).fetchone()
        if not row:
            print('  - [WARN] 权限集 %s 不存在, 跳过授权' % set_code)
            continue
        set_id = row[0]
        for code, _name, _rtype, _action in PERMISSIONS:
            prow = conn.execute(
                'SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
            if not prow:
                continue
            if conn.execute(
                    'SELECT 1 FROM permission_set_permissions WHERE %s=? '
                    'AND permission_id=?' % id_col,
                    (set_id, prow[0])).fetchone():
                continue
            if has_code_col:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_code, permission_id, granted, created_at) '
                    "VALUES (?, ?, ?, 1, datetime('now'))" % id_col,
                    (set_id, code, prow[0]))
            else:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_id, granted, created_at) '
                    "VALUES (?, ?, 1, datetime('now'))" % id_col,
                    (set_id, prow[0]))
            granted += 1
    print('  - [SUMMARY] permission_set_permissions: +%s' % granted)


def _resolve_parent(conn: sqlite3.Connection, preferred: str) -> str:
    if conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                    (preferred,)).fetchone():
        return preferred
    print('  - [WARN] 父菜单 %s 不存在，菜单挂顶层' % preferred)
    return ''


def _upsert_menu(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'menus'):
        print('  - menus 表不存在, 跳过菜单写入')
        return
    parent = _resolve_parent(conn, MENU['parent_menu'])
    required = json.dumps(MENU['required_permissions'], ensure_ascii=False)
    object_types = json.dumps([MENU['bo_id']], ensure_ascii=False)
    bindings = json.dumps(MENU_BO_BINDINGS, ensure_ascii=False)
    existing = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (MENU['menu_code'],)).fetchone()
    if existing:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, '
            'object_types=?, primary_object_type=?, bo_bindings=?, '
            'required_permissions=?, parent_menu=?, icon=?, color=?, '
            'description=?, sort_order=?, is_active=1, show_in_sidebar=1 '
            'WHERE menu_code=?',
            (MENU['menu_name'], MENU['menu_path'], 'object_list', object_types,
             MENU['bo_id'], bindings, required, parent, MENU['icon'],
             MENU['color'], MENU['description'], MENU['sort_order'],
             MENU['menu_code']))
        print('  - [UPDATE] 菜单 %s' % MENU['menu_code'])
    else:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, bo_bindings, "
            "required_permissions, parent_menu, icon, color, description, "
            "sort_order, is_active, show_in_sidebar, auto_generated) "
            "VALUES (?, ?, ?, 'object_list', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
            (MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
             object_types, MENU['bo_id'], bindings, required, parent,
             MENU['icon'], MENU['color'], MENU['description'],
             MENU['sort_order']))
        print('  - [NEW] 菜单 %s (%s)' % (MENU['menu_code'], MENU['menu_name']))

    if _table_exists(conn, 'menu_permissions'):
        row = conn.execute(
            'SELECT 1 FROM menu_permissions WHERE menu_code=?',
            (MENU['menu_code'],)).fetchone()
        hint = json.dumps(DATA_PERMISSION_HINT, ensure_ascii=False)
        if row:
            conn.execute(
                'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
                'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
                'is_active=1, data_permission_hint=? WHERE menu_code=?',
                (MENU['menu_name'], MENU['menu_path'], required, parent,
                 MENU['icon'], MENU['sort_order'], hint, MENU['menu_code']))
        else:
            conn.execute(
                'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
                'required_permissions, required_any_permission, parent_menu, '
                'icon, sort_order, is_active, data_permission_hint) '
                'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
                (MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
                 required, parent, MENU['icon'], MENU['sort_order'], hint))
        print('  - [SYNC] menu_permissions: %s' % MENU['menu_code'])


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v413] 开始: GR/IR 期间暂估 表 + 菜单权限')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        _do_tables(conn)
        _do_permissions(conn)
        _do_grants(conn)
        _upsert_menu(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """兼容连接上的重放（PG 测试夹具）：建表 + 索引（权限/菜单表缺失自动跳过）。"""
    _do_tables(conn)
    _do_permissions(conn)
    _do_grants(conn)
    _upsert_menu(conn)
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v413] FAIL: DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for table, required_cols in (
                (RUNS_TABLE, ('run_no', 'period_code', 'org_id',
                              'currency_code', 'as_of', 'status',
                              'posted_at', 'tenant_id')),
                (LINES_TABLE, ('run_id', 'line_no', 'source_object',
                               'source_line_id', 'qty_snapshot',
                               'price_snapshot', 'amount_snapshot',
                               'posting_date', 'accrual_account_id',
                               'reversed_by_line_id'))):
            if not _table_exists(conn, table):
                print('[v413] FAIL: 缺表 %s' % table)
                return False
            cols = {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}
            missing = [c for c in required_cols if c not in cols]
            if missing:
                print('[v413] FAIL: %s 缺列 %s' % (table, missing))
                return False
        if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' "
                "AND name='uidx_grir_accrual_run_period'").fetchone():
            print('[v413] FAIL: 缺唯一索引 uidx_grir_accrual_run_period')
            return False
        if _table_exists(conn, 'permissions'):
            for code, _name, _rtype, _action in PERMISSIONS:
                if not conn.execute('SELECT 1 FROM permissions WHERE code=?',
                                    (code,)).fetchone():
                    print('[v413] FAIL: 缺权限 %s' % code)
                    return False
        if _table_exists(conn, 'menus'):
            row = conn.execute(
                'SELECT page_type, is_active, show_in_sidebar, '
                'primary_object_type, required_permissions '
                'FROM menus WHERE menu_code=?', (MENU['menu_code'],)).fetchone()
            if not row:
                print('[v413] FAIL: 缺菜单 %s' % MENU['menu_code'])
                return False
            if (row[0] != 'object_list' or not row[1] or not row[2]
                    or row[3] != MENU['bo_id']):
                print('[v413] FAIL: 菜单属性不符: %s' % (row,))
                return False
            if 'grir_accrual:read' not in (row[4] or ''):
                print('[v413] FAIL: 菜单权限门槛缺失')
                return False
    finally:
        conn.close()
    print('[v413] PASS: 表 + 菜单权限就绪')
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v413] 开始回滚: 删除表 + 菜单退役')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % LINES_TABLE)
        conn.execute('DROP TABLE IF EXISTS %s' % RUNS_TABLE)
        if _table_exists(conn, 'menus'):
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                         (MENU['menu_code'],))
        if _table_exists(conn, 'menu_permissions'):
            conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                         (MENU['menu_code'],))
        if _table_exists(conn, 'permission_set_permissions'):
            for code, _name, _rtype, _action in PERMISSIONS:
                prow = conn.execute(
                    'SELECT id FROM permissions WHERE code=?',
                    (code,)).fetchone()
                if prow:
                    conn.execute(
                        'DELETE FROM permission_set_permissions '
                        'WHERE permission_id=?', (prow[0],))
        conn.commit()
        print('[v413] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v413] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback

if __name__ == '__main__':
    import sys

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(path)
    verify(path)