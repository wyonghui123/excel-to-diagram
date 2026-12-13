# -*- coding: utf-8 -*-
"""v552 —— items.barcode → item_barcodes 回填（M-1）+ 码型判定（M-2）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §8
  · M-1：每个非空 items.barcode 生成一条 is_primary=1 的 item_barcodes 行；
    跨商品重复码 / 已存在于子表的码不自动改写，只打印 [CONFLICT] 冲突清单待人工裁决；
  · M-2：校验位合法（GTIN-8/12/13/14）⇒ barcode_type='gtin'，否则 'internal'；
    回填行 description='migrated'，业务复核后可改型。

幂等: 按 (tenant_id, barcode) 全局行 / (tenant_id, item_id, is_primary=1) 判重。
回滚: 删除 description='migrated' 的回填行（不触碰人工维护行）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v552__item_barcode_backfill'

ITEM_TABLE = 'items'
TABLE = 'item_barcodes'
MIGRATED_DESC = 'migrated'


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def gtin_valid(code):
    """GTIN-8/12/13/14 校验位；非纯数字 / 其他长度一律 False。"""
    code = (code or '').strip()
    if not code.isdigit() or len(code) not in (8, 12, 13, 14):
        return False
    digits = [int(ch) for ch in code]
    total = 0
    for idx, digit in enumerate(reversed(digits[:-1])):
        total += digit * (3 if idx % 2 == 0 else 1)
    return (10 - total % 10) % 10 == digits[-1]


def _existing_global(conn, tenant_id, barcode):
    return bool(conn.execute(
        'SELECT 1 FROM %s WHERE tenant_id=? AND barcode=? AND location_id IS NULL'
        % TABLE, (tenant_id, barcode)).fetchone())


def _has_primary(conn, tenant_id, item_id):
    return bool(conn.execute(
        'SELECT 1 FROM %s WHERE tenant_id=? AND item_id=? AND is_primary=1'
        % TABLE, (tenant_id, item_id)).fetchone())


def migrate_conn(conn):
    """在已打开连接上回填（内存库 / 测试用；事务由调用方控制）。"""
    if not (_has_table(conn, ITEM_TABLE) and _has_table(conn, TABLE)):
        print('  - [SKIP] items / item_barcodes 不存在')
        return True

    rows = conn.execute(
        'SELECT id, tenant_id, barcode FROM %s '
        "WHERE barcode IS NOT NULL AND TRIM(barcode) <> '' ORDER BY id" % ITEM_TABLE
    ).fetchall()

    inserted = skipped = 0
    conflicts = []
    for item_id, tenant_id, raw in rows:
        barcode = str(raw).strip()
        tenant_id = int(tenant_id or 1)
        if _has_primary(conn, tenant_id, item_id):
            skipped += 1
            continue
        if _existing_global(conn, tenant_id, barcode):
            conflicts.append((item_id, barcode, '码已被子表占用（含跨商品重复）'))
            continue
        conn.execute(
            'INSERT INTO %s (item_id, barcode, barcode_type, uom_id, location_id, '
            'is_primary, status, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, NULL, NULL, 1, 'active', ?, ?, datetime('now'))" % TABLE,
            (item_id, barcode, 'gtin' if gtin_valid(barcode) else 'internal',
             MIGRATED_DESC, tenant_id))
        inserted += 1

    for item_id, barcode, reason in conflicts:
        print('  ! [CONFLICT] item_id=%s barcode=%s：%s（待人工裁决，未自动改码）'
              % (item_id, barcode, reason))
    print('  + 回填 %d 条主条码（跳过已有 %d 条，冲突 %d 条）'
          % (inserted, skipped, len(conflicts)))
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v552] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v552] 开始: items.barcode → item_barcodes 回填')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v552] 迁移提交完成')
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
        if not (_has_table(conn, ITEM_TABLE) and _has_table(conn, TABLE)):
            print('[v552 verify] [SKIP] 表不存在（快照库走 schema 建表）')
            return True
        total = conn.execute(
            'SELECT COUNT(*) FROM %s '
            "WHERE barcode IS NOT NULL AND TRIM(barcode) <> ''" % ITEM_TABLE).fetchone()[0]
        backfilled = conn.execute(
            "SELECT COUNT(*) FROM %s WHERE is_primary=1 AND description=?"
            % TABLE, (MIGRATED_DESC,)).fetchone()[0]
        print('[v552 verify] items 非空条码 %d 条 / 回填主条码 %d 条' % (total, backfilled))
        if backfilled < total:
            print('[v552 verify] [WARN] 差额可能来自冲突清单（需人工裁决）或人工维护行')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v552 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, TABLE):
            conn.execute('DELETE FROM %s WHERE description=?' % TABLE, (MIGRATED_DESC,))
        conn.commit()
        print('[v552 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback