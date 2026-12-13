# -*- coding: utf-8 -*-
"""v555 —— 商品门店可售枚举种子（item_listing_status / item_listing_source）。

依据:
  docs/specs/spec-item-master-data-2026-12-13.md §4.4（T10）
  · listing_status 三值：listed（可售）/ delisted（停售）/ blocked（禁售）；
  · listing_source 两值：manual（手工维护）/ rule（规则生成）。
  与 item_listings CHECK 约束、YAML enum_values 一致。

幂等: 按 enum_type id / (enum_type_id, code) 判重，已存在则 [SKIP]。
回滚: 删除本迁移的枚举值与枚举类型。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v555__item_listing_enum_seed'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

NEW_ENUMS = (
    ('item_listing_status', '商品门店可售状态', (
        ('listed', '可售', 'LISTED'),
        ('delisted', '停售', 'DELISTED'),
        ('blocked', '禁售', 'BLOCKED'),
    )),
    ('item_listing_source', '商品门店可售来源', (
        ('manual', '手工维护', 'MANUAL'),
        ('rule', '规则生成', 'RULE'),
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
        print('[v555] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v555] 开始: 商品门店可售枚举种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v555] 迁移提交完成')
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
            print('[v555 verify] [SKIP] enum_types 不存在（快照库走 schema 建表）')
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
            print('[v555 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v555 verify] OK: 2 个枚举类型 / 5 个枚举值')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v555 rollback] DB 不存在: %s' % path)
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
        print('[v555 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback