# -*- coding: utf-8 -*-
"""[v386 2026-11-27] 波次分配策略扩 7 值（P3-A 策略枚举）。

依据:
  - docs/specs/research-work-execution-p3-prioritization-2026-11-27.md 批 1
  - 头部产品（Fusion / Manhattan / SAP EWM）分配排序常用口径

内容（幂等）:
  1. `waves` / `wave_templates` 的 `allocation_mode` CHECK 由 3 值扩为 7 值：
     fefo / fifo / lifo + lefo（后到期先出）/ qty_desc / qty_asc / location_seq。
  2. 注册枚举类型 `wave_allocation_mode`（含 7 值；供下拉/值帮助，表缺失时跳过）。

口径:
  · SQLite 不支持改 CHECK ⇒ 按 v294 / v373 的 12 步重建法扩枚举，幂等。
  · 只扩字典，不改数据；存量行值不变。

回滚:
  rollback() 只删除本迁移新增的 4 个枚举值；CHECK 不回收（SQLite 列约束）。
"""
import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v386__wave_allocation_mode_enum'

TABLES = ('waves', 'wave_templates')
NEW_VALUES = ('lefo', 'qty_desc', 'qty_asc', 'location_seq')
BASE_VALUES = ('fefo', 'fifo', 'lifo')

ENUM_TYPE = ('wave_allocation_mode', '波次分配排序',
             '波次需求行的库存选批排序口径')
ENUM_VALUES = (
    ('fefo', '先到期先出', 'First Expired First Out'),
    ('fifo', '先进先出', 'First In First Out'),
    ('lifo', '后进先出', 'Last In First Out'),
    ('lefo', '后到期先出', 'Last Expired First Out'),
    ('qty_desc', '可用量优先（大→小）', 'Quantity Desc'),
    ('qty_asc', '可用量优先（小→大）', 'Quantity Asc'),
    ('location_seq', '库位拣货顺序', 'Location Sequence'),
)

_ALLOC_CHECK_RE = re.compile(
    r'CHECK\s*\(\s*allocation_mode\s+IN\s*\(([^)]*)\)\s*\)', re.IGNORECASE)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _table_sql(conn, name: str):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return row[0] if row and row[0] else None


def _check_values(conn, table: str):
    """返回 allocation_mode CHECK 内部取值串；无表 / 无 CHECK 返回 None。"""
    sql = _table_sql(conn, table)
    if not sql:
        return None
    match = _ALLOC_CHECK_RE.search(sql)
    return match.group(1) if match else None


def _check_allows_new(conn, table: str) -> bool:
    values = _check_values(conn, table)
    if values is None:
        return True
    return all("'%s'" % value in values for value in NEW_VALUES)


def ensure_allocation_mode_values(conn, table: str) -> bool:
    """把指定表的 allocation_mode CHECK 扩为 7 值；幂等。

    返回 True 表示执行了重建。测试夹具复用本函数，避免 DDL 双维护。
    """
    if not _table_exists(conn, table):
        return False
    if _check_allows_new(conn, table):
        return False
    sql = _table_sql(conn, table)
    match = _ALLOC_CHECK_RE.search(sql or '')
    if not match:
        return False
    values = match.group(1)
    added = ', '.join("'%s'" % value for value in NEW_VALUES
                      if "'%s'" % value not in values)
    new_sql = (sql[:match.start()]
               + 'CHECK (allocation_mode IN ({0}, {1}))'.format(values, added)
               + sql[match.end():])
    temp_table = '_{0}_v386'.format(table)
    new_sql = re.sub(
        r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?{0}["`\]]?'.format(
            re.escape(table)),
        'CREATE TABLE {0}'.format(temp_table), new_sql, count=1,
        flags=re.IGNORECASE)
    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(table))]
    col_list = ', '.join('"{0}"'.format(name) for name in columns)

    fk_was_on = conn.execute('PRAGMA foreign_keys').fetchone()[0]
    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute('PRAGMA legacy_alter_table=ON')
    try:
        conn.execute('BEGIN')
        conn.execute('DROP TABLE IF EXISTS {0}'.format(temp_table))
        conn.execute(new_sql)
        conn.execute('INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(
            temp_table, col_list, table))
        conn.execute('DROP TABLE {0}'.format(table))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(temp_table, table))
        for index_sql in index_sqls:
            conn.execute(index_sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table=OFF')
        conn.execute('PRAGMA foreign_keys={0}'.format(fk_was_on))
    print('  - [REBUILD] {0}.allocation_mode CHECK 追加 4 值'.format(table))
    return True


def _seed_enum(conn) -> None:
    """注册 wave_allocation_mode 枚举（enum_types 缺失时跳过）。"""
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('[%s] enum_types 缺失，跳过枚举注册' % MIGRATION_NAME)
        return
    type_id, type_name, description = ENUM_TYPE
    if conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                    (type_id,)).fetchone():
        print('  - [SKIP] 枚举类型 %s 已存在' % type_id)
    else:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, "
            "datetime('now'))", (type_id, type_name, description))
        print('  - [NEW] 枚举类型 %s' % type_id)
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values '
        'WHERE enum_type_id=?', (type_id,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in ENUM_VALUES:
        if conn.execute('SELECT 1 FROM enum_values WHERE enum_type_id=? '
                        'AND code=?', (type_id, code)).fetchone():
            print('    - [SKIP] 枚举值 %s.%s 已存在' % (type_id, code))
            continue
        sort_order += 1
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (type_id, code, name, name_en, sort_order))
        print('    - [NEW] 枚举值 %s.%s' % (type_id, code))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v386] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        rebuilt = False
        for table in TABLES:
            rebuilt = ensure_allocation_mode_values(conn, table) or rebuilt
        conn.execute('BEGIN IMMEDIATE')
        _seed_enum(conn)
        conn.commit()
        if not rebuilt:
            print('[v386] 无表或 CHECK 已含新值，跳过重建')
        print('[v386] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v386] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v386 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for table in TABLES:
            if not _table_exists(conn, table):
                print('[v386 verify] SKIP: 无 %s（精简库）' % table)
                continue
            if not _check_allows_new(conn, table):
                print('[v386 verify] FAIL: %s.allocation_mode CHECK 缺新值'
                      % table)
                ok = False
        if _table_exists(conn, 'enum_values'):
            for code, _name, _en in ENUM_VALUES:
                if not conn.execute(
                        'SELECT 1 FROM enum_values WHERE enum_type_id=? '
                        'AND code=?', ('wave_allocation_mode', code)).fetchone():
                    print('[v386 verify] FAIL: 缺枚举值 %s' % code)
                    ok = False
        print('[v386 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, 'enum_values'):
            conn.execute(
                'DELETE FROM enum_values WHERE enum_type_id=? AND code IN '
                '(%s)' % ','.join('?' * len(NEW_VALUES)),
                ['wave_allocation_mode'] + list(NEW_VALUES))
            conn.commit()
        print('[v386 rollback] 已删除 4 个新增枚举值（CHECK 不回收）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v386 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v386 波次分配策略枚举')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[
        args.command]
    sys.exit(0 if fn(target) else 1)
