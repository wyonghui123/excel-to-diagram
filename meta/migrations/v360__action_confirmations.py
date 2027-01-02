# -*- coding: utf-8 -*-
"""[v360 2026-11-23] 动作二次确认令牌表

依据: docs/specs/spec-action-kernel-p3-2026-11-23.md §15（A′ 服务端记录制）

内容:
  ``action_confirmations``：令牌 = 不透明 uuid 引用，真相在行；
  消费用单条 CAS（consumed_at IS NULL AND expires_at > now）保证一次性。

幂等: CREATE TABLE/INDEX IF NOT EXISTS。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v360__action_confirmations'

TABLE = 'action_confirmations'

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS action_confirmations (
    id VARCHAR(64) PRIMARY KEY,
    action_ref VARCHAR(120) NOT NULL,
    target_type VARCHAR(64),
    target_id VARCHAR(120) NOT NULL,
    params_digest VARCHAR(64) NOT NULL,
    issued_by VARCHAR(64) NOT NULL,
    issued_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    consumed_at DATETIME,
    consumed_by VARCHAR(64)
)
"""

INDEXES = (
    ('idx_confirmations_user_action',
     'CREATE INDEX IF NOT EXISTS idx_confirmations_user_action '
     'ON action_confirmations(issued_by, action_ref, consumed_at)'),
    ('idx_confirmations_expiry',
     'CREATE INDEX IF NOT EXISTS idx_confirmations_expiry '
     'ON action_confirmations(expires_at)'),
)


def migrate_conn(conn) -> bool:
    """conn 级迁移入口（SQLite / PG compat 通用）。"""
    try:
        conn.execute('BEGIN')
        conn.execute(TABLE_DDL)
        for _name, ddl in INDEXES:
            conn.execute(ddl)
        conn.commit()
        print('[v360] 完成：%s 与 2 个索引就绪' % TABLE)
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v360] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    """conn 级校验入口（SQLite / PG compat 通用）。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)
    ).fetchone()
    if not row:
        print('[v360 verify] FAIL: 缺表 %s' % TABLE)
        return False
    existing = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}
    missing = [name for name, _ddl in INDEXES if name not in existing]
    if missing:
        print('[v360 verify] FAIL: 缺索引 %s' % ', '.join(missing))
        return False
    print('[v360 verify] OK')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v360 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
