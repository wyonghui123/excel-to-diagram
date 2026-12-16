# -*- coding: utf-8 -*-
"""v582 —— measuring_point 状态统一为小写 active / inactive（p2 B9.3）。

背景：measuring_point 是纯启停主数据，2026-12-16 起 YAML 状态枚举由
ACTIVE/INACTIVE 归一为 lowercase active/inactive（B9.3 Taxonomy 状态枚举归零）。
本迁移同步存量库（沿用 v579 重建表模式）：

  1. 重建 measuring_points 表：status CHECK / DEFAULT 改小写两态；
  2. 存量 status 归一：lower(status)，retired→inactive 不太可能出现但兜底；
  3. enum_values 若存在 measuring_point 状态枚举则同步归一。

幂等：DDL 已为小写两态且存量无大写值时跳过重建；UPDATE 均带幂等条件。
"""
import re
import sqlite3

MIGRATION_NAME = 'v582__measuring_point_status_normalize'

TABLE = 'measuring_points'
ENUM_ID = 'active_status'

ENUM_CODE_MAP = {
    'ACTIVE': 'active',
    'INACTIVE': 'inactive',
    'retired': 'inactive',
}

STATUS_CHECK_RE = re.compile(r"(CHECK\s*\(\s*status\s+IN\s*\()([^)]*)(\)\s*\))",
                             re.IGNORECASE)


def _needs_normalize(sql):
    if not sql:
        return False
    if re.search(r"(?i:DEFAULT\s+)'(?:ACTIVE|INACTIVE|retired)'", sql):
        return True
    for match in STATUS_CHECK_RE.finditer(sql):
        for code in re.findall(r"'([^']*)'", match.group(2)):
            if code != code.lower() or code == 'retired':
                return True
    return False


def _new_sql(sql):
    def _normalize_check(match):
        codes = re.findall(r"'([^']*)'", match.group(2))
        normalized = []
        for code in codes:
            value = ENUM_CODE_MAP.get(code, code.lower())
            if value not in normalized:
                normalized.append(value)
        return match.group(1) + ', '.join("'%s'" % v for v in normalized) + match.group(3)

    new_sql = STATUS_CHECK_RE.sub(_normalize_check, sql, count=1)
    new_sql = re.sub(
        r"(status\s+VARCHAR\(\d+\)\s+NOT NULL\s+DEFAULT\s+)'([^']+)'",
        lambda m: m.group(1) + "'" + ENUM_CODE_MAP.get(m.group(2), m.group(2).lower()) + "'",
        new_sql, count=1, flags=re.IGNORECASE)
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
        print('[v582] 开始: measuring_point 状态归一为 active/inactive')
        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN')
        sql = _table_sql(conn, TABLE)
        rebuilt = False
        if not sql:
            print('[v582] [SKIP] 表不存在: %s' % TABLE)
        elif _needs_normalize(sql):
            cols = [row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)]
            indexes = [row[0] for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' "
                "AND tbl_name=? AND sql IS NOT NULL", (TABLE,))]
            col_list = ', '.join('"%s"' % c for c in cols)
            select_exprs = []
            for c in cols:
                if c == 'status':
                    select_exprs.append(
                        "CASE WHEN lower(status)='retired' THEN 'inactive' "
                        "ELSE lower(status) END")
                else:
                    select_exprs.append('"%s"' % c)
            old_name = '%s_v582_old' % TABLE
            conn.execute('ALTER TABLE %s RENAME TO %s' % (TABLE, old_name))
            conn.execute(_new_sql(sql))
            conn.execute(
                'INSERT INTO %s (%s) SELECT %s FROM %s'
                % (TABLE, col_list, ', '.join(select_exprs), old_name))
            conn.execute('DROP TABLE %s' % old_name)
            for index_sql in indexes:
                conn.execute(index_sql)
            rebuilt = True
        else:
            conn.execute(
                "UPDATE %s SET status = CASE WHEN lower(status)='retired' "
                "THEN 'inactive' ELSE lower(status) END "
                "WHERE status <> lower(status)" % TABLE)
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='enum_values'").fetchone():
            for old, new in ENUM_CODE_MAP.items():
                conn.execute(
                    'UPDATE enum_values SET code = ? '
                    'WHERE enum_type_id = ? AND code = ?', (new, ENUM_ID, old))
        conn.commit()
        print('[v582] 完成: 重建=%s' % rebuilt)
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
        sql = _table_sql(conn, TABLE)
        if sql and _needs_normalize(sql):
            bad.append('%s 状态 CHECK/DEFAULT 仍非小写两态' % TABLE)
        if sql:
            rows = conn.execute(
                "SELECT COUNT(*) FROM %s WHERE status <> lower(status)" % TABLE
            ).fetchone()
            if rows and rows[0]:
                bad.append('%s 仍有 %d 行大写 status' % (TABLE, rows[0]))
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='enum_values'").fetchone():
            rows = conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=? '
                "AND code IN ('ACTIVE','INACTIVE','retired')", (ENUM_ID,)).fetchall()
            if rows:
                bad.append('%s enum_values 仍有旧值: %s'
                           % (ENUM_ID, [r[0] for r in rows[:3]]))
        if bad:
            print('[v582 verify] [FAIL] ' + '; '.join(bad))
            return False
        print('[v582 verify] [OK]')
        return True
    finally:
        conn.close()
