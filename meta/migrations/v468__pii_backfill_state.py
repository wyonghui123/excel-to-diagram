# -*- coding: utf-8 -*-
"""v468 - PII 存量加密回填状态表（AC11 / §10.2）。

动作:
  1. 建 `pii_backfill_state`（按表记录回填状态，供读取闸门判断是否在回填期）；
  2. 状态取值 running / done / failed；`done` 后再次回填视为幂等（预期 0 行）。

回滚:
  删除 `pii_backfill_state`（回填结果已写入业务表，不回滚业务数据）。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v468__pii_backfill_state'

STATE_TABLE = 'pii_backfill_state'

_STATE_DDL = """
CREATE TABLE IF NOT EXISTS pii_backfill_state (
    table_name      TEXT PRIMARY KEY,
    phase           TEXT NOT NULL,
    scanned_rows    INTEGER NOT NULL DEFAULT 0,
    encrypted_rows  INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT,
    finished_at     TEXT
)
"""


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]
    ).fetchone())


def migrate_conn(conn):
    print('[v468] PII 存量加密回填状态表')
    try:
        conn.execute(_STATE_DDL)
        print('  - [TABLE] %s' % STATE_TABLE)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    checks = {'table.%s' % STATE_TABLE: _table_exists(conn, STATE_TABLE)}
    return {'ok': all(checks.values()), 'checks': checks}


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    print('[v468 rollback] 删除回填状态表')
    conn.execute('DROP TABLE IF EXISTS %s' % STATE_TABLE)
    conn.commit()
    return True


def rollback(db_path):
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback