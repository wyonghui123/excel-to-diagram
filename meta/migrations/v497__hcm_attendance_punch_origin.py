# -*- coding: utf-8 -*-
"""v497 —— 打卡记录补录溯源字段（补签链路 P1）。

依据:
  docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.4 / §11 S10
  补签审批通过后落一条人工打卡，并需保证「一张补签单只落一条打卡」。

范围（attendance_punch_records）:
  1. origin_type：补录来源单据类型码串（当前仅 MAKEUP_REQUEST；空=原始打卡）
  2. origin_id：补录来源单据主键
  3. 唯一索引 uq_attendance_punch_record_origin
     = U(tenant_id, origin_type, origin_id)
     两列同时为 NULL 表示原始打卡；SQLite / PostgreSQL 唯一索引允许多行含 NULL，
     故不影响存量打卡数据。

幂等 / 回滚:
  · 列已存在则跳过（PRAGMA table_info 判定）
  · 索引 CREATE ... IF NOT EXISTS
  · 回滚删除索引并 DROP COLUMN（SQLite < 3.35 时跳过删列）
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v497__hcm_attendance_punch_origin'

TABLE = 'attendance_punch_records'
INDEX = 'uq_attendance_punch_record_origin'

COLUMNS = (
    ('origin_type', 'TEXT'),
    ('origin_id', 'INTEGER'),
)


def _table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _do_columns(conn):
    if not _table_exists(conn, TABLE):
        print('  - [SKIP] 表不存在: {0}'.format(TABLE))
        return
    existing = _columns(conn, TABLE)
    for column, ddl in COLUMNS:
        if column in existing:
            print('  - [SKIP] 列已存在: {0}.{1}'.format(TABLE, column))
            continue
        conn.execute('ALTER TABLE {0} ADD COLUMN {1} {2}'.format(TABLE, column, ddl))
        print('  + ALTER {0} ADD {1} {2}'.format(TABLE, column, ddl))


def _do_index(conn):
    if not _table_exists(conn, TABLE):
        return
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS {0} ON {1}(tenant_id, origin_type, origin_id)'
        .format(INDEX, TABLE))
    print('  + CREATE UNIQUE INDEX {0}'.format(INDEX))


def _do_drop(conn):
    if not _table_exists(conn, TABLE):
        return
    conn.execute('DROP INDEX IF EXISTS {0}'.format(INDEX))
    print('  - DROP INDEX {0}'.format(INDEX))
    existing = _columns(conn, TABLE)
    for column, _ddl in reversed(COLUMNS):
        if column not in existing:
            continue
        try:
            conn.execute('ALTER TABLE {0} DROP COLUMN {1}'.format(TABLE, column))
            print('  - ALTER {0} DROP {1}'.format(TABLE, column))
        except sqlite3.OperationalError as exc:  # SQLite < 3.35
            print('  - [SKIP] 无法删除列 {0}.{1}: {2}'.format(TABLE, column, exc))


def migrate_conn(conn):
    print('[v497] 开始: 打卡记录补录溯源字段')
    conn.execute('BEGIN')
    _do_columns(conn)
    _do_index(conn)
    conn.commit()
    print('[v497] 迁移提交完成')
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v497] DB 不存在: {0}'.format(path))
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def rollback_conn(conn):
    print('[v497 rollback] 开始: 回收打卡补录溯源字段')
    conn.execute('BEGIN')
    _do_drop(conn)
    conn.commit()
    print('[v497 rollback] 回滚提交完成')
    return True


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v497 rollback] DB 不存在: {0}'.format(path))
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return rollback_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


def verify_conn(conn) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v497 verify] FAIL: 表不存在 {0}'.format(TABLE))
        return False
    existing = _columns(conn, TABLE)
    missing = [column for column, _ddl in COLUMNS if column not in existing]
    if missing:
        print('[v497 verify] FAIL: 缺列 {0}'.format(', '.join(missing)))
        return False
    idx = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (INDEX,)
    ).fetchone()
    if idx is None:
        print('[v497 verify] FAIL: 缺索引 {0}'.format(INDEX))
        return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v497 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()