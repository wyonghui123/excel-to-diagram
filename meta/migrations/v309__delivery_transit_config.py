"""[v309 2026-11-19] 交付类型在途配置列（T13a）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §34.2 / §34.3 T13a

范围:
  1. `type_definitions` 补 4 列：`transit_mode` / `transit_location_id` /
     `transit_org_id` / `transit_overdue_days`（交付类型配置，不重建表）。
  2. 种子：`scope_bo='delivery' AND level='header'` 的行 `transit_mode='memo'`。
     `internal_transfer` 的目标默认是 `inventory`，但 inventory 必须绑定
     `transit_location_id`（lint L8），存量库尚无在途库位，故种子统一 `memo`；
     运营配置好在途库位后再按类型切到 `inventory`。
  3. 枚举 `delivery_transit_mode`（none / memo / inventory）登记到
     `enum_types` / `enum_values`；表不存在时跳过（旧库 / 单元测试夹具）。

幂等:
  列存在则跳过；枚举先查后用；种子只更新 `transit_mode IS NULL` 的行。
  重复执行终态一致。

回滚:
  SQLite 删列有重建风险，`rollback()` 只清理枚举种子，保留 4 列。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v309__delivery_transit_config'

TYPE_TABLE = 'type_definitions'
SCOPE_BO = 'delivery'

#: (列名, SQLite 类型)
COLUMNS = (
    ('transit_mode', 'TEXT'),
    ('transit_location_id', 'INTEGER'),
    ('transit_org_id', 'INTEGER'),
    ('transit_overdue_days', 'INTEGER'),
)

#: 种子默认值（见模块 docstring 说明为何不是 inventory）
SEED_MODE = 'memo'

ENUM_NAME = 'delivery_transit_mode'
ENUM_DESCRIPTION = '交付在途承载模式：none=不登记 / memo=台账登记 / inventory=在途库存'
ENUM_VALUES = (
    ('none', '无在途', 'none'),
    ('memo', '台账登记', 'memo'),
    ('inventory', '在途库存', 'inventory'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {str(row[1]) for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _do_columns(conn: sqlite3.Connection) -> int:
    existing = _columns(conn, TYPE_TABLE)
    added = 0
    for name, sql_type in COLUMNS:
        if name in existing:
            print('  - [SKIP] 列 %s.%s 已存在' % (TYPE_TABLE, name))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TYPE_TABLE, name, sql_type))
        added += 1
        print('  - [ADD] 列 %s.%s' % (TYPE_TABLE, name))
    return added


def _do_seed(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        'UPDATE %s SET transit_mode = ? '
        "WHERE scope_bo = ? AND level = 'header' "
        "AND (transit_mode IS NULL OR transit_mode = '')" % TYPE_TABLE,
        (SEED_MODE, SCOPE_BO))
    if cur.rowcount:
        print('  - [SEED] 交付类型 transit_mode=%s × %s' % (SEED_MODE, cur.rowcount))
    else:
        print('  - [SKIP] 交付类型 transit_mode 已初始化')
    return int(cur.rowcount or 0)


def _enum_type_id(conn: sqlite3.Connection):
    """枚举类型主键是文本 slug（与 v216 等既有迁移一致），直接复用 ENUM_NAME。"""
    return ENUM_NAME


def _do_enum(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - enum_types / enum_values 不存在, 跳过枚举种子')
        return
    type_id = _enum_type_id(conn)
    exists = conn.execute(
        'SELECT 1 FROM enum_types WHERE id = ?', (type_id,)).fetchone()
    if exists:
        print('  - [SKIP] 枚举类型 %s 已存在 (id=%s)' % (ENUM_NAME, type_id))
    else:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
            (type_id, ENUM_NAME, ENUM_DESCRIPTION))
        print('  - [NEW] 枚举类型 %s (id=%s)' % (ENUM_NAME, type_id))

    for sort_order, (code, label, name_en) in enumerate(ENUM_VALUES, start=1):
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (type_id, code)).fetchone():
            continue
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (type_id, code, label, name_en, sort_order))
        print('    - [NEW] 枚举值 %s.%s' % (ENUM_NAME, code))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v309] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v309] 开始: 交付类型在途配置列')
        conn.execute('BEGIN IMMEDIATE')
        if not _table_exists(conn, TYPE_TABLE):
            raise RuntimeError('缺表 %s' % TYPE_TABLE)
        _do_columns(conn)
        _do_seed(conn)
        _do_enum(conn)
        conn.commit()
        print('[v309] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v309] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v309 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        existing = _columns(conn, TYPE_TABLE)
        for name, _ in COLUMNS:
            if name not in existing:
                print('[v309 verify] FAIL: 缺列 %s.%s' % (TYPE_TABLE, name))
                return False
        rows = conn.execute(
            'SELECT id, code FROM %s WHERE scope_bo = ? AND level = %s '
            "AND (transit_mode IS NULL OR transit_mode = '')"
            % (TYPE_TABLE, "'header'"), (SCOPE_BO,)).fetchall()
        if rows:
            for row in rows:
                print('[v309 verify] FAIL: delivery/%s (id=%s) 缺 transit_mode'
                      % (row[1], row[0]))
            return False
        if _table_exists(conn, 'enum_types'):
            row = conn.execute(
                'SELECT id FROM enum_types WHERE name = ?', (ENUM_NAME,)).fetchone()
            if row is None:
                print('[v309 verify] FAIL: 缺枚举 %s' % ENUM_NAME)
                return False
            missing = [
                code for code, _, _ in ENUM_VALUES
                if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                    (row[0], code)).fetchone() is None
            ]
            if missing:
                print('[v309 verify] FAIL: 缺枚举值 %s' % missing)
                return False
        print('[v309 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if (_table_exists(conn, 'enum_types')
                and _table_exists(conn, 'enum_values')):
            row = conn.execute(
                'SELECT id FROM enum_types WHERE name = ?', (ENUM_NAME,)).fetchone()
            if row is not None:
                conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                             (row[0],))
                conn.execute('DELETE FROM enum_types WHERE id = ?', (row[0],))
        conn.commit()
        print('[v309 rollback] 已清理枚举种子（4 列保留，避免重建表）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v309 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()
