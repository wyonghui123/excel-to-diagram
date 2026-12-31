# -*- coding: utf-8 -*-
"""v527：计件加班加成薪资项（ATT_PIECE_OT_PREMIUM）放开 item_code 列级 CHECK。

背景（spec §12.8.3 T7）：
  · attendance_payroll_input_lines.item_code 是列级 CHECK；
  · v526 已把 ATT_PIECE_OT_PREMIUM 播进 payroll_item_code 枚举字典，但 SQLite
    无法 ADD CONSTRAINT，必须整表重建才能让该编码真正可写入；
  · 重建沿用 v526 的「重命名表 + 复制数据 + 重建索引/视图」做法，存量行零丢失。

回滚：把 CHECK 收窄回 v526 之前的 11 个编码（仅当表内已无新编码行时可行，
因此 rollback 先删除 ATT_PIECE_OT_PREMIUM 行）。
"""
import re
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    check_in_values,
    extend_check_constraint,
    has_table,
    table_sql,
)

MIGRATION_NAME = 'v527__hcm_piece_ot_premium_item_code'

PARAMS = (('ATT_PIECE_OT_PREMIUM',),)

TABLE = 'attendance_payroll_input_lines'
COLUMN = 'item_code'

# v526 之前的列级 CHECK 值（回滚目标）
LEGACY_ITEM_CODES = (
    'ATT_WORK_MINUTES', 'ATT_OT_WEEKDAY', 'ATT_OT_REST_DAY', 'ATT_OT_HOLIDAY',
    'ATT_NIGHT_SHIFT_ALLOWANCE', 'ATT_SHIFT_ALLOWANCE', 'ATT_FULL_ATTENDANCE',
    'LEAVE_PAID_DAYS', 'LEAVE_UNPAID_DAYS', 'LATE_DEDUCTION',
    'ATT_PIECE_RATE_AMOUNT',
)
# 本迁移目标值：新增计件加班加成
NEW_ITEM_CODES = LEGACY_ITEM_CODES + ('ATT_PIECE_OT_PREMIUM',)

_CREATE_TABLE_RE = re.compile(
    r'^(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)["`\[]?'
    + re.escape(TABLE) + r'["`\]]?', re.IGNORECASE)


def _has_table(conn, table):
    return has_table(conn, table)


def _table_sql(conn, table):
    return table_sql(conn, table) or None


def _check_values(conn, table, column=COLUMN):
    """解析列级 CHECK 的枚举值列表；无 CHECK 返回 None。"""
    if not _has_table(conn, table):
        return None
    values = check_in_values(conn, table, column)
    return list(values) if values else None


def _rebuild_check(conn, table, column, values):
    """按 values 重写列级 CHECK 并整表重建（重命名 + 复制 + 索引/视图恢复）。"""
    sql = _table_sql(conn, table)
    if not sql:
        return False
    pattern = re.compile(
        r'CHECK\s*\(\s*' + re.escape(column) + r'\s+IN\s*\(([^)]*)\)\s*\)',
        re.IGNORECASE)
    match = pattern.search(sql)
    if not match:
        raise RuntimeError(
            '{0}.{1} 缺少 CHECK 子句，请人工确认'.format(table, column))

    quoted = ', '.join("'" + value.replace("'", "''") + "'" for value in values)
    new_sql = (sql[:match.start()]
               + 'CHECK ({0} IN ({1}))'.format(column, quoted)
               + sql[match.end():])

    new_table = table + '__new'
    create_new, replaced = _CREATE_TABLE_RE.subn(
        lambda mo: mo.group(1) + new_table, new_sql, count=1)
    if not replaced:
        raise RuntimeError('无法改写 CREATE TABLE 语句: {0}'.format(table))

    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    view_sqls = [
        (row[0], row[1]) for row in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")
        if re.search(r'\b{0}\b'.format(re.escape(table)), row[1], re.IGNORECASE)
    ]

    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('BEGIN')
        for name, _sql in view_sqls:
            conn.execute('DROP VIEW IF EXISTS "{0}"'.format(name))
        conn.execute(create_new)
        conn.execute('INSERT INTO "{0}" SELECT * FROM "{1}"'.format(new_table, table))
        conn.execute('DROP TABLE "{0}"'.format(table))
        conn.execute('ALTER TABLE "{0}" RENAME TO "{1}"'.format(new_table, table))
        for sql_text in index_sqls:
            conn.execute(sql_text)
        for _name, sql_text in view_sqls:
            conn.execute(sql_text)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
    return True


def _do_check(conn, values):
    """把 item_code CHECK 对齐到 values；已一致时不改动（幂等）。"""
    if not _has_table(conn, TABLE):
        print('  - [SKIP] %s 不存在' % TABLE)
        return False
    current = _check_values(conn, TABLE)
    if set(current or []) == set(values):
        print('  - [SKIP] item_code CHECK 已含 %s'
              % sorted(set(values) - set(current or [])))
        return False
    print('  · item_code CHECK: %s -> 新增 %s'
          % (current, sorted(set(values) - set(current or []))))
    if getattr(conn, 'is_pg_shim', False):
        return extend_check_constraint(conn, TABLE, COLUMN, values)
    return _rebuild_check(conn, TABLE, COLUMN, values)


def migrate_conn(conn):
    _do_check(conn, NEW_ITEM_CODES)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v527] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v527] 开始: ATT_PIECE_OT_PREMIUM 放开 item_code CHECK')
        # 重建独占事务（内部 BEGIN/COMMIT），与 v526 一致
        _do_check(conn, NEW_ITEM_CODES)
        print('[v527] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    if not _has_table(conn, TABLE):
        print('[v527 verify] FAIL: %s 缺失' % TABLE)
        return False
    current = _check_values(conn, TABLE)
    missing = [v for v in NEW_ITEM_CODES if v not in (current or [])]
    if missing:
        print('[v527 verify] FAIL: item_code CHECK 缺值 %s' % missing)
        return False
    print('[v527 verify] OK: item_code CHECK 含 %d 个编码' % len(NEW_ITEM_CODES))
    return True


def verify(db_path):
    """校验 item_code CHECK 已含 ATT_PIECE_OT_PREMIUM（只读）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v527 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if _has_table(conn, TABLE):
        conn.execute(
            'DELETE FROM %s WHERE item_code = ?' % TABLE,
            ('ATT_PIECE_OT_PREMIUM',))
    _do_check(conn, LEGACY_ITEM_CODES)
    return True


def rollback(db_path):
    """删除加成行并收窄 item_code CHECK（幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v527 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        if _has_table(conn, TABLE):
            conn.execute('BEGIN IMMEDIATE')
            conn.execute(
                'DELETE FROM %s WHERE item_code = ?' % TABLE,
                ('ATT_PIECE_OT_PREMIUM',))
            conn.commit()
        _do_check(conn, LEGACY_ITEM_CODES)
        print('[v527 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target)
    verify(target)