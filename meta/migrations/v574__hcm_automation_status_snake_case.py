# -*- coding: utf-8 -*-
"""v574 —— HCM 假勤 / 考勤申请 / 自动化任务状态值统一 snake_case 小写。

背景：状态语义 lint（D-SU-04 / §3.4）要求状态值全小写 snake_case，仅 work_order
存量 Title Case 豁免。以下 6 个对象合入时状态值用了大写，本次统一改小写：
  absence_requests / attendance_exception_appeals / attendance_makeup_requests /
  attendance_shift_swaps / automation_tasks / overtime_requests

本迁移：
  1. 重建 6 张表（SQLite 无法修改 CHECK 与 DEFAULT），CHECK 内状态值改小写；
  2. 存量 status 改为 lower(status)；
  3. enum_values 中对应状态枚举的 code 同步改小写。

幂等：DDL 已不含大写状态 CHECK 时跳过重建；enum_values 更新为幂等 UPDATE。
"""
import re
import sqlite3

MIGRATION_NAME = 'v574__hcm_automation_status_snake_case'

#: 表 → 状态枚举 type id
TABLES = {
    'absence_requests': 'absence_request_status',
    'attendance_exception_appeals': 'attendance_request_status',
    'attendance_makeup_requests': 'attendance_request_status',
    'attendance_shift_swaps': 'attendance_shift_swap_status',
    'automation_tasks': 'automation_task_status',
    'overtime_requests': 'overtime_request_status',
}
STATUS_CHECK_RE = re.compile(r"(CHECK\s*\(\s*status\s+IN\s*\()([^)]*)(\)\s*\))",
                             re.IGNORECASE)


def _has_uppercase_status_check(sql):
    for match in STATUS_CHECK_RE.finditer(sql or ''):
        if re.search(r"'[A-Z_]+'", match.group(2)):
            return True
    return False


def _new_sql(sql):
    def _lower_quote(match):
        return "'%s'" % match.group(1).lower()
    new_sql = STATUS_CHECK_RE.sub(
        lambda m: m.group(1)
        + re.sub(r"'([A-Z_]+)'", _lower_quote, m.group(2))
        + m.group(3),
        sql, count=1)
    new_sql = re.sub(
        r"(status\s+VARCHAR\(\d+\)\s+NOT NULL\s+DEFAULT\s+)'([A-Z_]+)'",
        lambda m: m.group(1) + "'" + m.group(2).lower() + "'",
        new_sql, count=1)
    return new_sql


def _table_sql(conn, table):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row[0] if row else ''


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    prev_legacy = conn.execute('PRAGMA legacy_alter_table').fetchone()[0]
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        print('[v574] 开始: 状态值统一小写')
        rebuilt = []
        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN')
        for table in TABLES:
            sql = _table_sql(conn, table)
            if not sql:
                print('[v574] [SKIP] 表不存在: %s' % table)
                continue
            if not _has_uppercase_status_check(sql):
                continue
            cols = [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]
            indexes = [row[0] for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' "
                "AND tbl_name=? AND sql IS NOT NULL", (table,))]
            col_list = ', '.join('"%s"' % c for c in cols)
            select_exprs = [
                ('lower(status)' if c == 'status' else '"%s"' % c)
                for c in cols
            ]
            old_name = '%s_v574_old' % table
            conn.execute('ALTER TABLE %s RENAME TO %s' % (table, old_name))
            conn.execute(_new_sql(sql))
            conn.execute(
                'INSERT INTO %s (%s) SELECT %s FROM %s'
                % (table, col_list, ', '.join(select_exprs), old_name))
            conn.execute('DROP TABLE %s' % old_name)
            for index_sql in indexes:
                conn.execute(index_sql)
            rebuilt.append(table)
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='enum_values'").fetchone():
            for enum_id in sorted(set(TABLES.values())):
                conn.execute(
                    'UPDATE enum_values SET code = lower(code) '
                    'WHERE enum_type_id = ? AND code <> lower(code)', (enum_id,))
        conn.commit()
        print('[v574] 完成: 重建 %d 张表 %s' % (len(rebuilt), ', '.join(rebuilt)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table = %d' % int(prev_legacy))
        conn.execute('PRAGMA foreign_keys=ON')
        conn.close()


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        bad = []
        for table in TABLES:
            sql = _table_sql(conn, table)
            if sql and _has_uppercase_status_check(sql):
                bad.append('%s CHECK 仍含大写状态' % table)
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='enum_values'").fetchone():
            for enum_id in sorted(set(TABLES.values())):
                rows = conn.execute(
                    'SELECT code FROM enum_values WHERE enum_type_id=? '
                    'AND code <> lower(code)', (enum_id,)).fetchall()
                if rows:
                    bad.append('%s enum_values 仍有大写: %s'
                               % (enum_id, [r[0] for r in rows[:3]]))
        if bad:
            print('[v574 verify] [FAIL] ' + '; '.join(bad))
            return False
        print('[v574 verify] [OK]')
        return True
    finally:
        conn.close()
