# -*- coding: utf-8 -*-
"""v466 - 访问审计保留清理（子规格 D-PII-07 §7.3）。

v464 的 DELETE 触发器无条件 ABORT，3 年保留期清理无法执行。本迁移把
DELETE 触发器改为「清理上下文表 `audit_purge_ctx` 无占位行时才拒绝」：

  · 定时作业在显式事务内插入占位行 → 批量删除 → 写清理审计 → 删除占位行；
  · 事务回滚 / 进程崩溃时占位行随事务回滚，触发器自动恢复拦截；
  · UPDATE 触发器保持无条件，审计仍不可篡改。

回滚: 恢复 v464 的无条件 DELETE 触发器并删除占位表。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v466__access_audit_retention'

AUDIT_TABLE = 'access_audit_logs'
PURGE_CTX_TABLE = 'audit_purge_ctx'
DELETE_TRIGGER = 'trg_access_audit_no_delete'
UPDATE_TRIGGER = 'trg_access_audit_no_update'

_CTX_DDL = """
CREATE TABLE IF NOT EXISTS audit_purge_ctx (
    id        INTEGER PRIMARY KEY CHECK (id = 1),
    opened_at TEXT NOT NULL
)
"""

_GUARDED_DELETE_TRIGGER = (
    "CREATE TRIGGER IF NOT EXISTS %s "
    "BEFORE DELETE ON %s "
    "WHEN NOT EXISTS (SELECT 1 FROM %s WHERE id = 1) "
    "BEGIN SELECT RAISE(ABORT, 'access_audit_logs is append-only'); END"
    % (DELETE_TRIGGER, AUDIT_TABLE, PURGE_CTX_TABLE)
)

_LEGACY_DELETE_TRIGGER = (
    "CREATE TRIGGER IF NOT EXISTS %s "
    "BEFORE DELETE ON %s BEGIN "
    "SELECT RAISE(ABORT, 'access_audit_logs is append-only'); END"
    % (DELETE_TRIGGER, AUDIT_TABLE)
)

_UNGUARDED_UPDATE_TRIGGER = (
    "CREATE TRIGGER IF NOT EXISTS %s "
    "BEFORE UPDATE ON %s BEGIN "
    "SELECT RAISE(ABORT, 'access_audit_logs is append-only'); END"
    % (UPDATE_TRIGGER, AUDIT_TABLE)
)


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]
    ).fetchone())


def _trigger_sql(conn, name):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", [name]
    ).fetchone()
    return row[0] if row else ''


def migrate(db_path, skip_backup=False):
    print('[v466] 访问审计保留清理（受控 DELETE）')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        if not _table_exists(conn, AUDIT_TABLE):
            print('  - [SKIP] 缺 %s，跳过' % AUDIT_TABLE)
            return False
        conn.execute(_CTX_DDL)
        conn.execute(_UNGUARDED_UPDATE_TRIGGER)
        conn.execute('DROP TRIGGER IF EXISTS %s' % DELETE_TRIGGER)
        conn.execute(_GUARDED_DELETE_TRIGGER)
        print('  - [TRIGGER] %s（受控）' % DELETE_TRIGGER)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path)
    try:
        checks = {
            'table.%s' % PURGE_CTX_TABLE: _table_exists(conn, PURGE_CTX_TABLE),
            'trigger.%s' % UPDATE_TRIGGER: bool(_trigger_sql(conn, UPDATE_TRIGGER)),
        }
        delete_sql = _trigger_sql(conn, DELETE_TRIGGER)
        checks['trigger.%s' % DELETE_TRIGGER] = PURGE_CTX_TABLE in delete_sql
        return {'ok': all(checks.values()), 'checks': checks}
    finally:
        conn.close()


def rollback(db_path):
    print('[v466 rollback] 恢复无条件 DELETE 触发器并删除清理上下文表')
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('DROP TRIGGER IF EXISTS %s' % DELETE_TRIGGER)
        conn.execute(_LEGACY_DELETE_TRIGGER)
        conn.execute('DROP TABLE IF EXISTS %s' % PURGE_CTX_TABLE)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback