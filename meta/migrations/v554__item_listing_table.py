# -*- coding: utf-8 -*-
"""v554 —— 商品门店可售 item_listings（1:N 门店可售范围）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §4.4（T10）
  · 一行 = 商品 × 门店 的可售状态；不承载价格 / 库存（F13）
  · uq_item_listing_scope(tenant_id, item_id, location_id) 保证「一商品一门店一条」
  · 可售状态 listed / delisted / blocked，禁售优先（I-15）
  · 有效窗口 valid_from / valid_to（含端点，空 = 不限，I-14）

幂等: CREATE TABLE / INDEX IF NOT EXISTS。
回滚: DROP TABLE item_listings（索引随表删）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v554__item_listing_table'

TABLE = 'item_listings'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: item_listings.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS item_listings (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'listed' CHECK (status IN ('listed', 'delisted', 'blocked')),
    valid_from DATETIME,
    valid_to DATETIME,
    source VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'rule')),
    block_reason TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_item_listings_location_id '
    'ON item_listings(location_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_listing_scope '
    'ON item_listings(tenant_id, item_id, location_id)',
    'CREATE INDEX IF NOT EXISTS idx_item_listing_location_status '
    'ON item_listings(location_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_item_listing_item ON item_listings(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_item_listings_id ON item_listings(id)',
    'CREATE INDEX IF NOT EXISTS idx_item_listings_tenant ON item_listings(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_item_listings_uid ON item_listings(uid)',
)

REQUIRED_COLUMNS = (
    'id', 'item_id', 'location_id', 'status', 'valid_from', 'valid_to',
    'source', 'block_reason', 'tenant_id', 'uid',
)

REQUIRED_INDEXES = (
    'uq_item_listing_scope',
    'idx_item_listing_location_status',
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
    conn.execute(TABLE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %s（含 %d 条索引）' % (TABLE, len(INDEX_SQLS)))
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v554] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v554] 开始: 商品门店可售 item_listings')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v554] 迁移提交完成')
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
            print('[v554 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE)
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
        if problems:
            print('[v554 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v554 verify] OK: %s 列 / 索引' % TABLE)
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v554 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE)
        conn.commit()
        print('[v554 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback