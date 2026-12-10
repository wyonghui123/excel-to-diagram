# -*- coding: utf-8 -*-
"""v492 — 外包执行模式与工时类型（P4 / G-13a / G-13b / G-13c）

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §12.10.3 / §13.8.2 P4 / §13.9.2 / §13.9.5 / §13.11

范围:
  1. work_orders: execution_mode（默认 internal，枚举 internal/supplier/mixed）
                 + outsourced_party_id（可空 INTEGER，供应商 party 引用）
  2. time_entries: labor_type（默认 work，枚举 work/travel/standby/training）
  3. timesheet_lines: labor_type（默认 work，同 time_entry 字典）
                    + time_entry_id（可空 INTEGER，混编用工桥）
  4. resources: external_worker_id（可空 INTEGER，弱引用 external_worker）
  5. 枚举字典：execution_mode / labor_type（内外同字典）

巡检 C17 / C18: 不在本迁移（服务层校验）。
验收 37–41 / 42–43 / 44–46: 不在本迁移（服务层 + 单测）。

幂等 / 回滚:
  · 列已存在则跳过（PRAGMA table_info 判定）
  · 枚举按 (enum_type_id, code) 幂等
  · 回滚仅删除本迁移新增列与枚举（SQLite 3.35+ 支持 DROP COLUMN）
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v492__outsourcing_labor_type'

COLUMNS = (
    ('work_orders', 'execution_mode', "TEXT NOT NULL DEFAULT 'internal'"),
    ('work_orders', 'outsourced_party_id', 'INTEGER'),
    ('time_entries', 'labor_type', "TEXT NOT NULL DEFAULT 'work'"),
    ('timesheet_lines', 'labor_type', "TEXT NOT NULL DEFAULT 'work'"),
    ('timesheet_lines', 'time_entry_id', 'INTEGER'),
    ('resources', 'external_worker_id', 'INTEGER'),
)

ENUMS = (
    ('work_order_execution_mode', '工单执行模式', (
        ('internal', '内部执行', 'internal'),
        ('supplier', '供应商整单外包', 'supplier'),
        ('mixed', '内外部混编', 'mixed'),
    )),
    ('labor_type', '工时类型', (
        ('work', '作业', 'work'),
        ('travel', '差旅', 'travel'),
        ('standby', '待命', 'standby'),
        ('training', '培训', 'training'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _do_columns(conn):
    for table, column, ddl in COLUMNS:
        if not _table_exists(conn, table):
            print('  - [SKIP] 表不存在: {0}'.format(table))
            continue
        if column in _columns(conn, table):
            print('  - [SKIP] 列已存在: {0}.{1}'.format(table, column))
            continue
        conn.execute('ALTER TABLE {0} ADD COLUMN {1} {2}'.format(table, column, ddl))
        print('  + ALTER {0} ADD {1} {2}'.format(table, column, ddl))


def _do_indexes(conn):
    """给弱引用列与桥接列加索引（查询 performance）。"""
    if _table_exists(conn, 'timesheet_lines'):
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_timesheet_line_time_entry_id '
            'ON timesheet_lines(time_entry_id)')
        print('  + CREATE INDEX idx_timesheet_line_time_entry_id')
    if _table_exists(conn, 'resources'):
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_resource_external_worker_id '
            'ON resources(external_worker_id)')
        print('  + CREATE INDEX idx_resource_external_worker_id')


def _do_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type {0}'.format(enum_type_id))
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum_type_id, code, name, name_en, sort_order))
            print('    + INSERT enum_value {0}.{1}'.format(enum_type_id, code))


def _do_remove_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        return
    placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_values WHERE enum_type_id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_types WHERE id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    print('  - DELETE {0} 个枚举类型'.format(len(ENUM_TYPE_IDS)))


def _do_drop_columns(conn):
    for table, column, _ddl in reversed(COLUMNS):
        if not _table_exists(conn, table) or column not in _columns(conn, table):
            continue
        try:
            conn.execute('ALTER TABLE {0} DROP COLUMN {1}'.format(table, column))
            print('  - ALTER {0} DROP {1}'.format(table, column))
        except sqlite3.OperationalError as exc:  # SQLite < 3.35
            print('  - [SKIP] 无法删除列 {0}.{1}: {2}'.format(table, column, exc))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v492] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v492] 开始: 外包执行模式与工时类型')
        _do_columns(conn)
        _do_indexes(conn)
        _do_enums(conn)
        conn.commit()
        print('[v492] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v492] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v492 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v492 rollback] 开始: 回收外包与工时结构与字典')
        if _table_exists(conn, 'timesheet_lines'):
            conn.execute('DROP INDEX IF EXISTS idx_timesheet_line_time_entry_id')
        if _table_exists(conn, 'resources'):
            conn.execute('DROP INDEX IF EXISTS idx_resource_external_worker_id')
        _do_remove_enums(conn)
        _do_drop_columns(conn)
        conn.commit()
        print('[v492 rollback] 回滚提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v492 rollback] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v492 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for table, column, _ddl in COLUMNS:
            if not _table_exists(conn, table) or column not in _columns(conn, table):
                print('[v492 verify] FAIL: 缺列 {0}.{1}'.format(table, column))
                return False
        if _table_exists(conn, 'enum_types'):
            for enum_type_id, _, values in ENUMS:
                if not conn.execute(
                        'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                    print('[v492 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
                    return False
                for code, _, _ in values:
                    if not conn.execute(
                            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                            (enum_type_id, code)).fetchone():
                        print('[v492 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                            enum_type_id, code))
                        return False
        print('[v492 verify] OK')
        return True
    finally:
        conn.close()
