# -*- coding: utf-8 -*-
"""v424 —— 序列号 relation_type CHECK 扩展 transfer（跨组织调拨）

依据: .trae/specs/excel-to-diagram/batch-serial-hu-alignment/spec.md FR-011

背景:
  `schema_generator.rebuild_table_with_checks` 对「已有 CHECK」的列一律跳过，
  因此 `sync_schema --apply` 无法把存量库的枚举 CHECK 扩出新值（先例 v266 / v395）。

范围:
  serial_numbers.relation_type CHECK:
    ('assembly', 'packaging')  ->  ('assembly', 'packaging', 'transfer')

做法:
  读取 sqlite_master 的 CREATE TABLE 原文 → 只替换 relation_type 的 CHECK 子句 →
  建 `__new` 表 → INSERT SELECT 复制 → DROP 旧表 → RENAME →
  按 sqlite_master 重建索引 / 触发器 / 引用本表的视图。全程单事务。

幂等:
  已含 transfer 时打印 [SKIP]；该列无 CHECK（早期建表）时也可直接写入，[SKIP]。
回滚:
  若已存在 relation_type='transfer' 的数据则拒绝回滚（避免静默丢业务数据），
  否则 CHECK 收窄回旧枚举。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v424__serial_relation_transfer'

SERIAL_TABLE = 'serial_numbers'
SERIAL_COLUMN = 'relation_type'
LEGACY_VALUES = ('assembly', 'packaging')
NEW_VALUE = 'transfer'


def _check_re(column):
    return re.compile(
        r"CHECK\s*\(\s*[\"`\[]?" + re.escape(column)
        + r"[\"`\]]?\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE)


def _table_sql(conn, table):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row[0] if row and row[0] else None


def _check_values(conn, table, column):
    sql = _table_sql(conn, table)
    if not sql:
        return None
    match = _check_re(column).search(sql)
    if not match:
        return []
    return [item.strip().strip("'\"") for item in match.group(1).split(',')]


def _view_closure(conn, table):
    """返回需临时删除再恢复的视图闭包：直接引用 table 的视图 + 依赖它们的视图。"""
    rows = [(row[0], row[1]) for row in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")]
    seeds = {name for name, sql in rows
             if re.search(r'\b{0}\b'.format(re.escape(table)), sql, re.IGNORECASE)}
    changed = True
    while changed:
        changed = False
        for name, sql in rows:
            if name in seeds:
                continue
            if any(re.search(r'\b{0}\b'.format(re.escape(dep)), sql, re.IGNORECASE)
                   for dep in seeds):
                seeds.add(name)
                changed = True
    return [(name, sql) for name, sql in rows if name in seeds]


def _rebuild_check(conn, table, column, values):
    """把 table.column 的 CHECK 替换为给定取值集合；返回是否发生重建。"""
    sql = _table_sql(conn, table)
    if not sql:
        return False
    match = _check_re(column).search(sql)
    if not match:
        raise RuntimeError(
            '{0}.{1} 缺少 CHECK 子句，请用 sync_schema --check 人工确认'.format(
                table, column))

    quoted = ', '.join("'" + value.replace("'", "''") + "'" for value in values)
    new_sql = (sql[:match.start()]
               + 'CHECK ({0} IN ({1}))'.format(column, quoted)
               + sql[match.end():])

    new_table = table + '__new'
    create_new, replaced = re.subn(
        r'^(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)["`\[]?'
        + re.escape(table) + r'["`\]]?',
        lambda mo: mo.group(1) + new_table,
        new_sql, count=1, flags=re.IGNORECASE)
    if not replaced:
        raise RuntimeError('无法改写 CREATE TABLE 语句: {0}'.format(table))

    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    view_sqls = _view_closure(conn, table)
    seq_row = conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()

    conn.execute('PRAGMA foreign_keys=OFF')
    # 存量库可能存在依赖缺失的损坏视图（如 v_supplier_uninvoiced_line 已被删除），
    # 新版 RENAME 会重新解析全部视图并报错；legacy 模式只做最小改写。
    conn.execute('PRAGMA legacy_alter_table=ON')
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
        # 视图间存在依赖，按「能建先建」的多轮重试恢复
        pending = list(view_sqls)
        while pending:
            failed = []
            for name, sql_text in pending:
                try:
                    conn.execute(sql_text)
                except sqlite3.Error:
                    failed.append((name, sql_text))
            if len(failed) == len(pending):
                raise RuntimeError(
                    '视图重建失败: {0}'.format([name for name, _ in failed]))
            pending = failed
        if seq_row and seq_row[0] is not None:
            conn.execute(
                'UPDATE sqlite_sequence SET seq=? WHERE name=?', (seq_row[0], table))
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA legacy_alter_table=OFF')
    return True


def migrate(db_path, skip_backup=False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    path = Path(db_path)
    if not path.exists():
        print('[v424] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        print('[v424] 开始: serial_numbers.relation_type CHECK 扩展 transfer')
        if not _table_sql(conn, SERIAL_TABLE):
            print('[v424] [SKIP] 表 {0} 不存在'.format(SERIAL_TABLE))
            return True
        current = _check_values(conn, SERIAL_TABLE, SERIAL_COLUMN)
        if NEW_VALUE in (current or []):
            print('[v424] [SKIP] {0}.{1} 已含 {2}'.format(
                SERIAL_TABLE, SERIAL_COLUMN, NEW_VALUE))
            return True
        if current == []:
            # 该列本就没有 CHECK，新值可直接写入
            print('[v424] [SKIP] {0}.{1} 无 CHECK 约束'.format(
                SERIAL_TABLE, SERIAL_COLUMN))
            return True
        values = list(current) + [NEW_VALUE]
        _rebuild_check(conn, SERIAL_TABLE, SERIAL_COLUMN, values)
        print('[v424] {0}.{1} CHECK -> {2}'.format(
            SERIAL_TABLE, SERIAL_COLUMN, values))
        print('[v424] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v424] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v424 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        current = _check_values(conn, SERIAL_TABLE, SERIAL_COLUMN)
        if current is None:
            print('[v424 verify] FAIL: 表 {0} 不存在'.format(SERIAL_TABLE))
            return False
        if current and NEW_VALUE not in current:
            print('[v424 verify] FAIL: {0}.{1} 缺 {2}（实际 {3}）'.format(
                SERIAL_TABLE, SERIAL_COLUMN, NEW_VALUE, current))
            return False
        print('[v424 verify]', 'PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v424 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        if not _table_sql(conn, SERIAL_TABLE):
            print('[v424 rollback] [SKIP] 表不存在')
            return True
        row = conn.execute(
            'SELECT COUNT(*) FROM "{0}" WHERE {1}=?'.format(
                SERIAL_TABLE, SERIAL_COLUMN), (NEW_VALUE,)).fetchone()
        if row and row[0]:
            print('[v424 rollback] [ABORT] {0}.{1}={2} 仍有 {3} 行，请先清理数据'
                  .format(SERIAL_TABLE, SERIAL_COLUMN, NEW_VALUE, row[0]))
            return False
        if not _check_values(conn, SERIAL_TABLE, SERIAL_COLUMN):
            print('[v424 rollback] [SKIP] 无 CHECK 约束')
            return True
        _rebuild_check(conn, SERIAL_TABLE, SERIAL_COLUMN, list(LEGACY_VALUES))
        print('[v424 rollback] {0}.{1} CHECK -> {2}'.format(
            SERIAL_TABLE, SERIAL_COLUMN, list(LEGACY_VALUES)))
        print('[v424 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v424 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)