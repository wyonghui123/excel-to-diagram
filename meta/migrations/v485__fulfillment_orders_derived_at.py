# -*- coding: utf-8 -*-
"""v485 — 履约单头状态派生水位

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §6.2 H（头状态由行状态派生）/ §6.7（提货核销）

范围:
  fulfillment_orders 增加 fulfillment_derived_at（TEXT，UTC 时间戳）。

为什么需要:
  CAP-29 RollupSpec 每次派生都会刷新水位；「派生值不变但输入变了」的陈旧
  数据只能靠水位判定。原型 v471 建表时漏了该列，这里补齐并回填基线。

幂等 / 回滚:
  · 列已存在时只回填 NULL 行，可重复执行
  · 回滚删除该列（SQLite 3.35+ 支持 DROP COLUMN；不支持时返回 False）
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v485__fulfillment_orders_derived_at'

TABLE = 'fulfillment_orders'
COLUMN = 'fulfillment_derived_at'


def _columns(conn) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v485] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v485] 开始: fulfillment_orders 补派生水位')
        conn.execute('BEGIN IMMEDIATE')
        if COLUMN in _columns(conn):
            print('  - [SKIP] %s.%s 已存在' % (TABLE, COLUMN))
        else:
            conn.execute('ALTER TABLE %s ADD COLUMN %s TEXT' % (TABLE, COLUMN))
            print('  - [NEW] %s.%s' % (TABLE, COLUMN))
        conn.execute(
            'UPDATE %s SET %s = updated_at '
            'WHERE %s IS NULL AND updated_at IS NOT NULL'
            % (TABLE, COLUMN, COLUMN))
        conn.commit()
        print('[v485] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v485] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v485 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if COLUMN not in _columns(conn):
            print('[v485 verify] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
            return False
    finally:
        conn.close()
    print('[v485 verify] OK: %s.%s 存在' % (TABLE, COLUMN))
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v485 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if COLUMN not in _columns(conn):
            print('[v485 rollback] SKIP: 列不存在')
            return True
        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, COLUMN))
        conn.commit()
        print('[v485 rollback] 已删除 %s.%s' % (TABLE, COLUMN))
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v485 rollback] FAIL: %s' % exc)
        return False
    finally:
        conn.close()