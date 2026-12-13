# -*- coding: utf-8 -*-
"""v556 —— 物料组属性模板 item_group_attributes（类目级模板行）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §4.5 / §5.2 I-19 / I-20（T14）
  · 一行 = 类目（item_groups）× 属性编码（attribute_definitions.code）的模板项
  · uq_item_group_attribute(tenant_id, item_group_id, attribute_code)
    保证「一类目一属性一条」
  · 父类目模板对子类目生效靠读取时合并，不在表内复制行（I-20）
  · attribute_code 为编码逻辑引用，不落真外键（父表主键是 id）

幂等: CREATE TABLE / INDEX IF NOT EXISTS。
回滚: DROP TABLE item_group_attributes（索引随表删）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v556__item_group_attribute_table'

TABLE = 'item_group_attributes'

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: item_group_attributes.yaml）
TABLE_SQL = """CREATE TABLE IF NOT EXISTS item_group_attributes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_group_id INTEGER NOT NULL,
    attribute_code VARCHAR(60) NOT NULL,
    is_required INTEGER NOT NULL DEFAULT 0,
    default_value_text TEXT,
    display_order INTEGER NOT NULL DEFAULT 100,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id)
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_item_group_attributes_item_group_id '
    'ON item_group_attributes(item_group_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_item_group_attribute '
    'ON item_group_attributes(tenant_id, item_group_id, attribute_code)',
    'CREATE INDEX IF NOT EXISTS idx_item_group_attribute_code '
    'ON item_group_attributes(attribute_code)',
    'CREATE INDEX IF NOT EXISTS idx_item_group_attributes_display_order '
    'ON item_group_attributes(display_order)',
    'CREATE INDEX IF NOT EXISTS idx_item_group_attributes_tenant '
    'ON item_group_attributes(tenant_id)',
)

REQUIRED_COLUMNS = (
    'id', 'item_group_id', 'attribute_code', 'is_required',
    'default_value_text', 'display_order', 'tenant_id',
)

REQUIRED_INDEXES = (
    'uq_item_group_attribute',
    'idx_item_group_attribute_code',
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
        print('[v556] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v556] 开始: 物料组属性模板 item_group_attributes')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v556] 迁移提交完成')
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
            print('[v556 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE)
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
            print('[v556 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v556 verify] OK: %s 列 / 索引' % TABLE)
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v556 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE)
        conn.commit()
        print('[v556 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback