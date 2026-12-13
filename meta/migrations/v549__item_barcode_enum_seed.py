# -*- coding: utf-8 -*-
"""v549 —— 商品条码枚举种子（item_barcode_type / item_barcode_status）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §3（item_barcodes）/ §8（T8 迁移）
  · barcode_type 四值：gtin（标准码，校验位合法）/ internal（内部码）/
    plu（生鲜秤码）/ supplier（供应商码），与 item_barcodes CHECK 约束一致；
  · barcode_status 两值：active / inactive。

幂等: 按 enum_type id / (enum_type_id, code) 判重，已存在则 [SKIP]。
回滚: 删除本迁移的枚举值与枚举类型。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v549__item_barcode_enum_seed'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

NEW_ENUMS = (
    ('item_barcode_type', '商品条码类型', (
        ('gtin', '标准条码', 'GTIN'),
        ('internal', '内部码', 'INTERNAL'),
        ('plu', '生鲜秤码', 'PLU'),
        ('supplier', '供应商码', 'SUPPLIER'),
    )),
    ('item_barcode_status', '商品条码状态', (
        ('active', '启用', 'ACTIVE'),
        ('inactive', '停用', 'INACTIVE'),
    )),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def migrate_conn(conn):
    """在已打开连接上播种枚举（内存库 / 测试用；事务由调用方控制）。"""
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return True
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "datetime('now'))" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)

        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "datetime('now'))" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v549] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v549] 开始: 商品条码枚举种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v549] 迁移提交完成')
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
        if not _has_table(conn, ENUM_TYPE_TABLE):
            print('[v549 verify] [SKIP] enum_types 不存在（快照库走 schema 建表）')
            return True
        problems = []
        for enum_type_id, _, values in NEW_ENUMS:
            if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                (enum_type_id,)).fetchone():
                problems.append('缺枚举类型: %s' % enum_type_id)
                continue
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,)).fetchall()}
            miss = [v[0] for v in values if v[0] not in codes]
            if miss:
                problems.append('枚举 %s 缺值: %s' % (enum_type_id, ', '.join(miss)))
        if problems:
            print('[v549 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v549 verify] OK: 2 个枚举类型 / 6 个枚举值')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v549 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        conn.commit()
        print('[v549 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback