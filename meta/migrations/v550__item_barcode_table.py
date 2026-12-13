# -*- coding: utf-8 -*-
"""v550 —— 商品条码子表 item_barcodes（1:N 条码真源）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §3 / §8（M-3）
  · 唯一性三条部分索引：
      uq_item_barcode_global —— (tenant_id, barcode) WHERE location_id IS NULL
      uq_item_barcode_store  —— (tenant_id, location_id, barcode) WHERE location_id IS NOT NULL
      uq_item_barcode_primary—— (tenant_id, item_id) WHERE is_primary = 1
  · items.barcode 自本迁移起降级为派生只读列（原单列唯一索引 uidx_items_barcode 删除），
    唯一性判定只走本表（I-35）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；DROP INDEX IF EXISTS。
回滚: DROP TABLE item_barcodes（索引随表删）；不恢复 items 旧唯一索引（派生列不再唯一）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v550__item_barcode_table'

TABLE = 'item_barcodes'
LEGACY_INDEX = 'uidx_items_barcode'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: item_barcodes.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS item_barcodes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    barcode VARCHAR(30) NOT NULL,
    barcode_type VARCHAR(20) NOT NULL DEFAULT 'gtin' CHECK (barcode_type IN ('gtin', 'internal', 'plu', 'supplier')),
    uom_id INTEGER,
    location_id INTEGER,
    is_primary INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_item_barcodes_location_id '
    'ON item_barcodes(location_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_barcode_global '
    'ON item_barcodes(tenant_id, barcode) WHERE location_id IS NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_barcode_store '
    'ON item_barcodes(tenant_id, location_id, barcode) WHERE location_id IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_barcode_primary '
    'ON item_barcodes(tenant_id, item_id) WHERE is_primary = 1',
    'CREATE INDEX IF NOT EXISTS idx_item_barcode_uom ON item_barcodes(uom_id)',
    'CREATE INDEX IF NOT EXISTS idx_item_barcodes_id ON item_barcodes(id)',
    'CREATE INDEX IF NOT EXISTS idx_item_barcodes_tenant ON item_barcodes(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_item_barcodes_uid ON item_barcodes(uid)',
)

REQUIRED_COLUMNS = (
    'id', 'item_id', 'barcode', 'barcode_type', 'uom_id', 'location_id',
    'is_primary', 'status', 'description', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'uq_item_barcode_global',
    'uq_item_barcode_store',
    'uq_item_barcode_primary',
    'idx_item_barcode_uom',
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _index_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("{0}")'.format(table)).fetchall()]


def migrate_conn(conn):
    """在已打开连接上建表 + 索引 + 删除 items.barcode 旧唯一索引。"""
    conn.execute(TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    if _has_table(conn, 'items'):
        conn.execute('DROP INDEX IF EXISTS %s' % LEGACY_INDEX)
    print('  + CREATE TABLE %s（含 %d 条索引），DROP %s'
          % (TABLE, len(INDEX_SQLS), LEGACY_INDEX))
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v550] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v550] 开始: 商品条码子表 item_barcodes')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v550] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, TABLE):
            print('[v550 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE)
            return True
        problems = []
        columns = set(_column_names(conn, TABLE))
        missing = [c for c in REQUIRED_COLUMNS if c not in columns]
        if missing:
            problems.append('缺列: %s' % ', '.join(missing))
        indexes = set(_index_names(conn, TABLE))
        miss_idx = [i for i in REQUIRED_INDEXES if i not in indexes]
        if miss_idx:
            problems.append('缺索引: %s' % ', '.join(miss_idx))
        if LEGACY_INDEX in set(_index_names(conn, 'items')):
            problems.append('残留旧唯一索引: %s' % LEGACY_INDEX)
        if problems:
            print('[v550 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v550 verify] OK: %s 列 / 索引，旧索引已删除' % TABLE)
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v550 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE)
        conn.commit()
        print('[v550 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback