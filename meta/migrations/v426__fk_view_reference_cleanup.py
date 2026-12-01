# -*- coding: utf-8 -*-
"""v426 —— 清理指向兼容视图的无效外键

背景:
  `receipt_lines` / `shipment_lines` / `org_legal_entity` 已由历史迁移改为兼容视图
  （底层分别是 delivery_lines / orgs）。但存量表仍保留指向这些视图的 FK：

    vendor_invoice_lines.receipt_line_id        -> receipt_lines(id)
    customer_invoice_lines.shipment_line_id     -> shipment_lines(id)
    asset_financial_links.legal_entity_org_id   -> org_legal_entity(id)

  SQLite 的 FK 父表必须是实表；父表为视图时，任何 DML 和
  `PRAGMA foreign_key_check` 都会直接抛 "foreign key mismatch"，
  进而打断 schema_sync_guard 预热与启动期 schema 同步。

做法:
  读取 sqlite_master 的 CREATE TABLE 原文 → 删除 REFERENCES 视图的
  FOREIGN KEY 子句（视图目标仅保留逻辑关系，不再落物理 FK）→
  建 `__new` 表 → INSERT SELECT 复制 → DROP 旧表 → RENAME →
  重建索引 / 触发器 / 依赖视图。全程单事务。

幂等:
  表中已无指向视图的 FK 时打印 [SKIP]。
回滚:
  无效外键不可恢复（恢复即重新引入 bug），rollback 为 no-op。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v426__fk_view_reference_cleanup'

# 可能是「兼容视图」的 FK 父表：指向它们的 FK 一律删除
VIEW_FK_TARGETS = ('receipt_lines', 'shipment_lines', 'org_legal_entity')

TARGET_TABLES = (
    'vendor_invoice_lines',
    'customer_invoice_lines',
    'asset_financial_links',
)

_FK_RE = re.compile(
    r',?\s*FOREIGN\s+KEY\s*\([^)]*\)\s*REFERENCES\s+'
    r'["`\[]?(\w+)["`\]]?\s*\([^)]*\)',
    re.IGNORECASE,
)


def _table_sql(conn, table):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row[0] if row and row[0] else None


def _view_fk_targets(conn, table):
    """返回该表当前 FK 中指向视图的父表名集合。"""
    names = set()
    for row in conn.execute(
            'PRAGMA foreign_key_list("{0}")'.format(table)):
        names.add(row[2])
    return {name for name in names if name in VIEW_FK_TARGETS}


def _strip_view_fks(sql):
    """删除 REFERENCES 视图的 FK 子句，返回 (新 SQL, 删除条数)。"""
    removed = []

    def repl(match):
        if match.group(1) in VIEW_FK_TARGETS:
            removed.append(match.group(0).strip(' ,'))
            return ''
        return match.group(0)

    return _FK_RE.sub(repl, sql), len(removed)


def _view_closure(conn, table):
    """直接引用 table 的视图 + 依赖它们的视图（重建前摘、重建后按轮恢复）。"""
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


def _rebuild_without_view_fks(conn, table):
    """按去掉视图 FK 的 DDL 重建表；返回是否发生重建。"""
    sql = _table_sql(conn, table)
    if not sql:
        return False
    new_sql, removed = _strip_view_fks(sql)
    if not removed:
        return False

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
    # 存量库存在依赖缺失对象的损坏视图，新版 RENAME 会重解析全库视图而报错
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
    path = Path(db_path)
    if not path.exists():
        print('[v426] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        print('[v426] 开始: 清理指向兼容视图的无效外键')
        changed = 0
        for table in TARGET_TABLES:
            if not _table_sql(conn, table):
                print('[v426] [SKIP] 表 {0} 不存在'.format(table))
                continue
            targets = _view_fk_targets(conn, table)
            if not targets:
                print('[v426] [SKIP] {0} 无视图外键'.format(table))
                continue
            if _rebuild_without_view_fks(conn, table):
                print('[v426] {0}: 删除视图外键 {1}'.format(
                    table, sorted(targets)))
                changed += 1
        print('[v426] 完成，重建 {0} 张表'.format(changed))
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v426] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v426 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        for table in TARGET_TABLES:
            if not _table_sql(conn, table):
                continue
            targets = _view_fk_targets(conn, table)
            if targets:
                print('[v426 verify] FAIL: {0} 仍指向视图 {1}'.format(
                    table, sorted(targets)))
                return False
            try:
                conn.execute('PRAGMA foreign_key_check("{0}")'.format(table))
            except sqlite3.Error as exc:
                print('[v426 verify] FAIL: {0} 外键检查异常: {1}'.format(
                    table, exc))
                return False
        print('[v426 verify]', 'PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    # 恢复指向视图的 FK 只会重新引入 "foreign key mismatch"，故不做回滚
    print('[v426 rollback] [SKIP] 无效外键不可恢复（数据无损失）')
    return True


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