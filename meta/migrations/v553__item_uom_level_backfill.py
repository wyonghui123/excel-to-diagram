# -*- coding: utf-8 -*-
"""v553 —— item_uom_conversions 层级回填（M-4）+ 层级唯一索引。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §8
  · level_no = 同商品内按 factor 升序去重后的秩（1 起）；factor 相等视为同一层，
    此时唯一索引无法建立 —— 打印 [CONFLICT] 清单，保留人工裁决后再建索引的权利
    （本迁移会尝试建索引，失败只告警不中断）；
  · is_sales_uom = (uom_id == items.sales_uom)。

幂等: 同商品内已出现 level_no > 1 视为已回填，跳过层级重算；is_sales_uom 每次重算。
回滚: level_no / is_sales_uom 复位为默认值（1 / 0）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v553__item_uom_level_backfill'

ITEM_TABLE = 'items'
CONV_TABLE = 'item_uom_conversions'
LEVEL_INDEX = 'idx_item_uom_conv_level_unique'
LEVEL_INDEX_SQL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(tenant_id, item_id, level_no)'
    % (LEVEL_INDEX, CONV_TABLE))


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def migrate_conn(conn):
    """在已打开连接上回填（内存库 / 测试用；事务由调用方控制）。"""
    if not _has_table(conn, CONV_TABLE):
        print('  - [SKIP] item_uom_conversions 不存在')
        return True
    columns = set(_column_names(conn, CONV_TABLE))
    if not {'level_no', 'is_sales_uom'}.issubset(columns):
        print('  - [SKIP] level_no / is_sales_uom 列不存在（先执行 v551）')
        return True

    rows = conn.execute(
        'SELECT id, item_id, tenant_id, uom_id, factor, level_no FROM %s '
        'ORDER BY item_id, factor, id' % CONV_TABLE).fetchall()
    by_item = {}
    for conv_id, item_id, tenant_id, uom_id, factor, level_no in rows:
        by_item.setdefault(item_id, []).append(
            (conv_id, tenant_id, uom_id, factor, level_no))

    conflicts = []
    updated = 0
    for item_id, item_rows in by_item.items():
        if any((level or 1) > 1 for _, _, _, _, level in item_rows):
            print('  - [SKIP] item_id=%s 已有层级 > 1，视为已回填' % item_id)
            continue
        distinct = sorted({float(entry[3]) for entry in item_rows})
        rank = {factor: idx + 1 for idx, factor in enumerate(distinct)}
        for conv_id, _tenant_id, _uom_id, factor, _level in item_rows:
            conn.execute('UPDATE %s SET level_no=? WHERE id=?' % CONV_TABLE,
                         (rank[float(factor)], conv_id))
            updated += 1
        if len(distinct) != len(item_rows):
            conflicts.append(item_id)

    for item_id in conflicts:
        print('  ! [CONFLICT] item_id=%s 存在 factor 相等行，已按同一层写入，'
              '唯一索引需人工裁决后建立' % item_id)

    if _has_table(conn, ITEM_TABLE):
        conn.execute(
            'UPDATE %s SET is_sales_uom = CASE WHEN uom_id = '
            '(SELECT sales_uom FROM %s WHERE %s.id = %s.item_id) THEN 1 ELSE 0 END'
            % (CONV_TABLE, ITEM_TABLE, ITEM_TABLE, CONV_TABLE))

    try:
        conn.execute(LEVEL_INDEX_SQL)
        print('  + CREATE UNIQUE INDEX %s' % LEVEL_INDEX)
    except Exception as exc:  # noqa: BLE001 - 唯一约束冲突按后端归一为告警
        if not (isinstance(exc, sqlite3.IntegrityError)
                or 'unique' in str(exc).lower()
                or 'duplicate' in str(exc).lower()):
            raise
        print('  ! [WARN] %s 未建立：存在 factor 相等的同层行，人工裁决后执行：%s'
              % (LEVEL_INDEX, LEVEL_INDEX_SQL))
    print('  + 回填层级 %d 行（冲突商品 %d 个）' % (updated, len(conflicts)))
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v553] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v553] 开始: item_uom_conversions 层级回填')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v553] 迁移提交完成')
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
        if not _has_table(conn, CONV_TABLE):
            print('[v553 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % CONV_TABLE)
            return True
        columns = set(_column_names(conn, CONV_TABLE))
        problems = [c for c in ('level_no', 'is_sales_uom') if c not in columns]
        if problems:
            print('[v553 verify] FAIL: 缺列 %s' % ', '.join(problems))
            return False
        default_rows = conn.execute(
            'SELECT COUNT(*) FROM %s WHERE level_no IS NULL OR level_no < 1'
            % CONV_TABLE).fetchone()[0]
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % CONV_TABLE).fetchall()}
        if LEVEL_INDEX not in indexes:
            print('[v553 verify] [WARN] %s 未建立（factor 相等冲突待裁决）' % LEVEL_INDEX)
        if default_rows:
            print('[v553 verify] FAIL: %d 行 level_no 非法' % default_rows)
            return False
        print('[v553 verify] OK: level_no / is_sales_uom 已回填')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v553 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, CONV_TABLE):
            conn.execute('DROP INDEX IF EXISTS %s' % LEVEL_INDEX)
            conn.execute('UPDATE %s SET level_no=1, is_sales_uom=0' % CONV_TABLE)
        conn.commit()
        print('[v553 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback