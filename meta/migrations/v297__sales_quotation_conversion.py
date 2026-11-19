# -*- coding: utf-8 -*-
"""[v297 2026-11-17] 销售报价转化：转化记录表 + 订单派生回链列

依据:
  docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §3.3 / §7.3 / §11

范围:
  ① 新建 sales_quotation_conversions（转化事实权威源；order_id 唯一）
  ② sales_orders.quote_id（派生回链，可空）
  ③ sales_order_lines.quote_line_id（派生回链，可空）
  ④ 各回链列索引（报价 360 / 追溯反查）

口径:
  ① 存量库用 SQLite ALTER TABLE ADD COLUMN 追加列，不能带 REFERENCES 子句；
     外键由 generated_schema.sql（新建库，来自 schema yaml relations）承担，
     存量库一致性由转化服务同事务写入保证。
  ② 列可空：非报价转化订单行为完全不变。
  ③ 幂等：PRAGMA table_info 探测后才加列 / 建索引。

回滚:
  删索引 → 删转化表；两列保留为 stub（禁止 migration 内 DROP COLUMN）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v297__sales_quotation_conversion'

CONVERSION_TABLE = 'sales_quotation_conversions'

CONVERSION_DDL = """
CREATE TABLE IF NOT EXISTS sales_quotation_conversions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL,
    order_id INTEGER UNIQUE NOT NULL,
    price_mode VARCHAR(32) NOT NULL DEFAULT 'carry'
        CHECK (price_mode IN ('carry', 'recompute_amount', 'repricing')),
    converted_at DATETIME,
    converted_by INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (quote_id) REFERENCES sales_quotations(id),
    FOREIGN KEY (order_id) REFERENCES sales_orders(id)
)
"""

CONVERSION_INDEXES = (
    ('uidx_sales_quotation_conversion_order',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_conversion_order '
     'ON sales_quotation_conversions(order_id)'),
    ('idx_sales_quotation_conversion_quote',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_conversion_quote '
     'ON sales_quotation_conversions(quote_id, converted_at)'),
)

#: (table, column, ddl_type)
COLUMNS = (
    ('sales_orders', 'quote_id', 'INTEGER'),
    ('sales_order_lines', 'quote_line_id', 'INTEGER'),
)

#: (table, index, column)
LINK_INDEXES = (
    ('sales_orders', 'idx_sales_order_quote', 'quote_id'),
    ('sales_order_lines', 'idx_sales_order_line_quote', 'quote_line_id'),
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _index_exists(conn, index):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        [index]).fetchone()
    return row is not None


def _do_table(conn):
    if _table_exists(conn, CONVERSION_TABLE):
        print('[v297] SKIP: %s 已存在' % CONVERSION_TABLE)
    else:
        conn.execute(CONVERSION_DDL)
        print('[v297] CREATE: %s' % CONVERSION_TABLE)
    for name, ddl in CONVERSION_INDEXES:
        if not _index_exists(conn, name):
            conn.execute(ddl)
            print('[v297] CREATE INDEX: %s' % name)


def _do_columns(conn):
    for table, column, ddl_type in COLUMNS:
        if not _table_exists(conn, table):
            print('[v297] SKIP: 表 %s 不存在（未加列 %s）' % (table, column))
            continue
        if column in _columns(conn, table):
            print('[v297] SKIP: %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (table, column, ddl_type))
        print('[v297] ADD COLUMN: %s.%s %s' % (table, column, ddl_type))


def _do_link_indexes(conn):
    for table, index, column in LINK_INDEXES:
        if not _table_exists(conn, table):
            continue
        if _index_exists(conn, index):
            continue
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s(%s)'
                     % (index, table, column))
        print('[v297] CREATE INDEX: %s(%s)' % (index, column))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v297] 开始: 报价转化记录表 + 订单回链列')
    conn = _connect(db_path)
    try:
        _do_table(conn)
        _do_columns(conn)
        _do_link_indexes(conn)
        conn.commit()
        print('[v297] 完成: 报价转化记录表 + 订单回链列')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, CONVERSION_TABLE):
            problems.append('缺少表 %s' % CONVERSION_TABLE)
        else:
            expected = {'quote_id', 'order_id', 'price_mode', 'converted_at',
                        'converted_by'}
            missing = expected - _columns(conn, CONVERSION_TABLE)
            if missing:
                problems.append('表 %s 缺列 %s'
                                % (CONVERSION_TABLE, ', '.join(sorted(missing))))
        for name, _ddl in CONVERSION_INDEXES:
            if not _index_exists(conn, name):
                problems.append('缺少索引 %s' % name)
        for table, column, _ddl_type in COLUMNS:
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
                continue
            if column not in _columns(conn, table):
                problems.append('缺少列 %s.%s' % (table, column))
        for _table, index, _column in LINK_INDEXES:
            if not _index_exists(conn, index):
                problems.append('缺少索引 %s' % index)
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v297] FAIL: %s' % problem)
        return False
    print('[v297] PASS: 转化记录表 + 2 回链列 + 4 索引齐备')
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v297] 开始回滚: 删除转化索引与转化表（回链列保留为 stub）')
    conn = _connect(db_path)
    try:
        for _table, index, _column in LINK_INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % index)
            print('[v297] DROP INDEX: %s' % index)
        for name, _ddl in CONVERSION_INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
            print('[v297] DROP INDEX: %s' % name)
        conn.execute('DROP TABLE IF EXISTS %s' % CONVERSION_TABLE)
        print('[v297] DROP TABLE: %s' % CONVERSION_TABLE)
        conn.commit()
        print('[v297] 注: quote_id / quote_line_id 列保留（禁止 DROP COLUMN）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
