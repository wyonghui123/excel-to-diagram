# -*- coding: utf-8 -*-
"""[v317 2026-11-20] 跨法人内部购销 P2-1 数据层。

依据:
  docs/specs/spec-intercompany-iso-so-po-2026-11-20.md v1.3 §4 / §10（T8）
  docs/specs/spec-internal-trade-ssot-2026-11-19.md v1.4 D6 / D10 / D16

范围:
  1. sales_orders.source_purchase_order_id（内部 SO → 内部 PO，头 1:1）
  2. sales_order_lines.source_purchase_order_line_id（行 1:1）
  3. vendor_invoice_lines.shipment_line_id（跨法人直发锚点）
  4. 放宽两处 CHECK：sales_order_lines.price_source 追加 internal_po；
     vendor_invoices.match_mode 追加 shipment_based
  5. 两条部分唯一索引（NULL 不参与唯一）

注意:
  `rebuild_table_with_checks()` 只给「无 CHECK」的列追加约束，不会更新已有
  CHECK 的取值列表（meta/core/schema_generator.py L342-346），因此本迁移自带
  `_rebuild_with_check()` 做「现有值 ∪ 目标值」的整表重建。

幂等:
  列：PRAGMA table_info 先查后加；CHECK：目标值已在列表内则跳过；
  索引：CREATE ... IF NOT EXISTS。

回滚:
  SQLite 不支持 DROP COLUMN，列保留；CHECK 保持放宽（超集），不回退。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v317__internal_iso_pairing_fields'

COLUMNS = (
    ('sales_orders', 'source_purchase_order_id', 'INTEGER'),
    ('sales_order_lines', 'source_purchase_order_line_id', 'INTEGER'),
    ('vendor_invoice_lines', 'shipment_line_id', 'INTEGER'),
)

UNIQUE_INDEXES = (
    ('uidx_sales_order_source_po', 'sales_orders',
     'source_purchase_order_id'),
    ('uidx_sales_order_line_source_po_line', 'sales_order_lines',
     'source_purchase_order_line_id'),
)

NORMAL_INDEXES = (
    ('idx_vendor_invoice_line_shipment', 'vendor_invoice_lines',
     'shipment_line_id'),
)

CHECKS = (
    ('sales_order_lines', 'price_source',
     ('rate_table', 'manual', 'internal_po')),
    ('vendor_invoices', 'match_mode',
     ('po_based', 'gr_based', 'shipment_based')),
)

REBUILD_SUFFIX = '__v317'


def _connect(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.isolation_level = None  # 显式 BEGIN / COMMIT
    return conn


def _table_exists(conn, table):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table)}


def _ensure_columns(conn, source, target):
    """补齐重建表中缺失的列。

    存量库的列可能是 ALTER TABLE 追加的（sqlite_master 的 CREATE 语句里
    未必包含），重建时若不补，后续 INSERT ... SELECT 会报无此列。
    """
    existing = {item[1] for item in conn.execute(
        'PRAGMA table_info(%s)' % target)}
    for _cid, name, ctype, _notnull, _dflt, _pk in conn.execute(
            'PRAGMA table_info(%s)' % source):
        if name in existing:
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN "%s" %s' % (
            target, name, ctype or 'TEXT'))
        print('  - [ADD] 重建表补列 %s.%s' % (target, name))


def _check_pattern(column):
    return re.compile(
        r'CHECK\s*\(\s*"?%s"?\s+IN\s*\(([^)]*)\)\s*\)' % re.escape(column),
        re.IGNORECASE)


def _check_values(conn, table, column):
    """返回现有 CHECK 的取值集合；无表 / 无 CHECK 返回 None。"""
    if not _table_exists(conn, table):
        return None
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    if not row or not row[0]:
        return None
    match = _check_pattern(column).search(row[0])
    if not match:
        return None
    return {
        item.strip().strip("'\"")
        for item in match.group(1).split(',') if item.strip()
    }


def _rebuild_with_check(conn, table, column, values):
    """把目标值并入已有 CHECK（现有值 ∪ 目标值），其余定义保持不变。"""
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 %s 不存在' % table)
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    if not row or not row[0]:
        print('  - [SKIP] %s 无可读 DDL' % table)
        return
    sql = row[0]
    match = _check_pattern(column).search(sql)
    if not match:
        print('  - [SKIP] %s.%s 无 CHECK（不受限）' % (table, column))
        return
    existing = [item.strip().strip("'\"")
                for item in match.group(1).split(',') if item.strip()]
    if set(values) <= set(existing):
        print('  - [SKIP] %s.%s CHECK 已含 %s' % (
            table, column, ', '.join(values)))
        return
    merged = existing + [value for value in values if value not in existing]
    clause = 'CHECK ({0} IN ({1}))'.format(
        column,
        ', '.join("'{0}'".format(value.replace("'", "''"))
                  for value in merged))
    new_sql = sql[:match.start()] + clause + sql[match.end():]
    rebuild = table + REBUILD_SUFFIX
    new_sql = re.sub(
        r'(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(["\[]?)%s(["\]]?)'
        % re.escape(table),
        r'\g<1>%s' % rebuild, new_sql, count=1, flags=re.IGNORECASE)

    index_sqls = [item[0] for item in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    view_sqls = [
        (item[0], item[1]) for item in conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='view' AND sql IS NOT NULL")
        if re.search(r'\b%s\b' % re.escape(table), item[1], re.IGNORECASE)
    ]
    col_list = ', '.join(
        '"{0}"'.format(name) for name in
        [item[1] for item in conn.execute('PRAGMA table_info(%s)' % table)])

    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('BEGIN')
        for name, _view_sql in view_sqls:
            conn.execute('DROP VIEW IF EXISTS "%s"' % name)
        conn.execute('DROP TABLE IF EXISTS %s' % rebuild)
        conn.execute(new_sql)
        _ensure_columns(conn, table, rebuild)
        conn.execute('INSERT INTO %s (%s) SELECT %s FROM %s' % (
            rebuild, col_list, col_list, table))
        conn.execute('DROP TABLE %s' % table)
        conn.execute('ALTER TABLE %s RENAME TO %s' % (rebuild, table))
        for index_sql in index_sqls:
            conn.execute(index_sql)
        for _name, view_sql in view_sqls:
            conn.execute(view_sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
    print('  - [REBUILD] %s.%s CHECK 追加 %s' % (
        table, column, ', '.join(values)))


def _create_indexes(conn):
    for name, table, column in UNIQUE_INDEXES:
        columns = _columns(conn, table)
        if column not in columns:
            print('  - [SKIP] 缺表/列 %s.%s' % (table, column))
            continue
        # 唯一键必须按租户隔离：与生成器的 tenant 表唯一索引口径一致
        prefix = 'tenant_id, ' if 'tenant_id' in columns else ''
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(%s%s) '
            'WHERE %s IS NOT NULL' % (name, table, prefix, column, column))
        print('  - [INDEX] %s' % name)
    for name, table, column in NORMAL_INDEXES:
        if column not in _columns(conn, table):
            print('  - [SKIP] 缺表/列 %s.%s' % (table, column))
            continue
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s(%s)' % (
            name, table, column))
        print('  - [INDEX] %s' % name)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v317] DB 不存在: %s' % db_path)
        return False
    print('[v317] 开始: 跨法人内部购销 P2-1 数据层')
    conn = _connect(db_path)
    try:
        for table, column, ddl in COLUMNS:
            columns = _columns(conn, table)
            if not columns:
                print('  - [SKIP] 表 %s 不存在' % table)
                continue
            if column in columns:
                print('  - [SKIP] 列 %s.%s 已存在' % (table, column))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
                table, column, ddl))
            print('  - [ADD] 列 %s.%s' % (table, column))
        for table, column, values in CHECKS:
            _rebuild_with_check(conn, table, column, values)
        _create_indexes(conn)
        print('[v317] 迁移提交完成')
        return True
    except Exception:
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v317 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        ok = True
        for table, column, _ddl in COLUMNS:
            if column not in _columns(conn, table):
                print('[v317 verify] FAIL: 缺列 %s.%s' % (table, column))
                ok = False
        for table, column, values in CHECKS:
            current = _check_values(conn, table, column)
            if current is None:
                print('[v317 verify] FAIL: %s.%s 无 CHECK' % (table, column))
                ok = False
            elif not set(values) <= current:
                print('[v317 verify] FAIL: %s.%s CHECK 缺 %s' % (
                    table, column, sorted(set(values) - current)))
                ok = False
        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        for name, _table, _column in UNIQUE_INDEXES + NORMAL_INDEXES:
            if name not in names:
                print('[v317 verify] FAIL: 缺索引 %s' % name)
                ok = False
        if ok:
            print('[v317 verify] OK')
        return ok
    finally:
        conn.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v317__internal_iso_pairing_fields.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
