# -*- coding: utf-8 -*-
"""[v303 2026-11-19] 交付对象里程碑 / 在途 / 并发列补齐（T1）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §19 / §23 / §33.1 T1

范围:
  1. deliveries 新增：
       released_at / closed_at / cancelled_at（里程碑时刻）
       doc_version（乐观锁 / 事件顺序）
       dispatch_source（发运执行方 self / counterparty）
       shipped_by（发运人）
       transit_mode / transit_location_id / transit_org_id（在途配置与虚拟位置）
       reopen_of_id（重开关联，终态不回退）
  2. delivery_lines 新增 variance_reason（行级差异原因）。

幂等:
  按 PRAGMA 判断列是否存在，已存在则跳过。

回滚:
  SQLite 不支持删列；rollback 仅清理本次新增列上的数据（置 NULL / 0），
  列定义保留，由重建库兜底。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v303__delivery_milestone_columns'

DELIVERY_COLUMNS = (
    ('released_at', 'DATETIME'),
    ('closed_at', 'DATETIME'),
    ('cancelled_at', 'DATETIME'),
    ('doc_version', 'INTEGER NOT NULL DEFAULT 0'),
    ('dispatch_source', 'VARCHAR(20)'),
    ('shipped_by', 'VARCHAR(40)'),
    ('transit_mode', "VARCHAR(16) NOT NULL DEFAULT 'none'"),
    ('transit_location_id', 'INTEGER'),
    ('transit_org_id', 'INTEGER'),
    ('reopen_of_id', 'INTEGER'),
)

DELIVERY_LINE_COLUMNS = (
    ('variance_reason', 'VARCHAR(200)'),
)


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _add_columns(conn, table, columns):
    existing = _columns(conn, table)
    added = []
    for name, ddl in columns:
        if name in existing:
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
        added.append(name)
    print('  - [ALTER] %s 新增列 %s' % (table, ', '.join(added) or '无'))
    return added


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v303] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v303] 开始: 交付里程碑 / 在途 / 并发列')
        conn.execute('BEGIN IMMEDIATE')
        _add_columns(conn, 'deliveries', DELIVERY_COLUMNS)
        _add_columns(conn, 'delivery_lines', DELIVERY_LINE_COLUMNS)
        conn.commit()
        print('[v303] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v303] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v303 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        missing = []
        delivery_cols = _columns(conn, 'deliveries')
        line_cols = _columns(conn, 'delivery_lines')
        for name, _ in DELIVERY_COLUMNS:
            if name not in delivery_cols:
                missing.append('deliveries.%s' % name)
        for name, _ in DELIVERY_LINE_COLUMNS:
            if name not in line_cols:
                missing.append('delivery_lines.%s' % name)
        if missing:
            print('[v303 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        print('[v303 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v303 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v303 rollback] 开始（SQLite 不支持删列，仅清空新增列数据）')
        conn.execute('BEGIN IMMEDIATE')
        delivery_cols = _columns(conn, 'deliveries')
        for name, _ in DELIVERY_COLUMNS:
            if name not in delivery_cols:
                continue
            if name == 'doc_version':
                conn.execute('UPDATE deliveries SET doc_version = 0')
            elif name == 'transit_mode':
                conn.execute("UPDATE deliveries SET transit_mode = 'none'")
            else:
                conn.execute('UPDATE deliveries SET %s = NULL' % name)
        line_cols = _columns(conn, 'delivery_lines')
        if 'variance_reason' in line_cols:
            conn.execute('UPDATE delivery_lines SET variance_reason = NULL')
        conn.commit()
        print('[v303 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v303 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        if not migrate(db):
            sys.exit(1)
        sys.exit(0 if verify(db) else 1)
