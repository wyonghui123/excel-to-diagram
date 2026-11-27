# -*- coding: utf-8 -*-
"""[v385 2026-11-27] 备件需求行补倒冲原则 flushing_principle（D2）。

依据:
  - docs/specs/spec-wms-work-execution-gap-closure-2026-11-27.md §11.1
  - SOT：倒冲触发时点按需求行声明，不按全局开关

内容（幂等）:
  - ALTER TABLE work_definition_item_requirements
      ADD COLUMN flushing_principle VARCHAR(30)
      CHECK (flushing_principle IN ('manual','start','finish','available_at_location'))
  - 存量行保持 NULL = 按 supply_type 推导（pull→start，其余→manual）
  - 注册枚举类型 flushing_principle + 4 个枚举值（供下拉/值帮助；表缺失时跳过）

回滚:
  - 删除枚举值/类型；ALTER TABLE ... DROP COLUMN（SQLite >= 3.35）
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v385__requirement_flushing_principle'
TABLE = 'work_definition_item_requirements'
COLUMN = 'flushing_principle'
COLUMN_DEF = (
    "VARCHAR(30) CHECK (%s IN ('manual', 'start', 'finish', "
    "'available_at_location'))" % COLUMN)

ENUM_TYPE = ('flushing_principle', '倒冲原则',
             '拉式倒冲触发时点（仅 pull 需求行生效）')
ENUM_VALUES = (
    ('manual', '手工', 'Manual'),
    ('start', '工序开始', 'Start'),
    ('finish', '工序完成', 'Finish'),
    ('available_at_location', '线边可用时', 'Available at Location'),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _column_exists(conn, table, column) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _seed_enum(conn) -> None:
    """注册 flushing_principle 枚举（enum_types 缺失时跳过）。"""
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
        print('[%s] DB 不存在: %s' % (MIGRATION_NAME, db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TABLE):
            print('[%s] %s 不存在，请先执行 schema 同步'
                  % (MIGRATION_NAME, TABLE))
            return False
        conn.execute('BEGIN IMMEDIATE')
        if _column_exists(conn, TABLE, COLUMN):
            print('[%s] 列 %s 已存在，跳过'
                  % (MIGRATION_NAME, COLUMN))
        else:
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                         % (TABLE, COLUMN, COLUMN_DEF))
            print('[%s] 已添加 %s.%s' % (MIGRATION_NAME, TABLE, COLUMN))
        _seed_enum(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[%s verify] FAIL: DB 不存在' % MIGRATION_NAME)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _table_exists(conn, TABLE) \
            and _column_exists(conn, TABLE, COLUMN)
        if not ok:
            print('[%s verify] FAIL: 缺 %s.%s'
                  % (MIGRATION_NAME, TABLE, COLUMN))
        if _table_exists(conn, 'enum_types'):
            type_id = ENUM_TYPE[0]
            if not conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                (type_id,)).fetchone():
                print('[%s verify] FAIL: 缺枚举类型 %s'
                      % (MIGRATION_NAME, type_id))
                ok = False
            else:
                actual = {r[0] for r in conn.execute(
                    'SELECT code FROM enum_values WHERE enum_type_id=?',
                    (type_id,))}
                expected = {code for code, _n, _e in ENUM_VALUES}
                if not expected.issubset(actual):
                    print('[%s verify] FAIL: %s 缺值 %s'
                          % (MIGRATION_NAME, type_id,
                             sorted(expected - actual)))
                    ok = False
        print('[%s verify]' % MIGRATION_NAME, 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _table_exists(conn, 'enum_types'):
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?',
                         (ENUM_TYPE[0],))
            conn.execute('DELETE FROM enum_types WHERE id=?', (ENUM_TYPE[0],))
            print('[%s rollback] 已删除枚举类型 %s'
                  % (MIGRATION_NAME, ENUM_TYPE[0]))
        if _column_exists(conn, TABLE, COLUMN):
            conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, COLUMN))
            print('[%s rollback] 已删除 %s.%s'
                  % (MIGRATION_NAME, TABLE, COLUMN))
        else:
            print('[%s rollback] 列不存在，跳过' % MIGRATION_NAME)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[%s rollback] 失败: %s' % (MIGRATION_NAME, exc))
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description=MIGRATION_NAME)
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
