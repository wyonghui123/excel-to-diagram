# -*- coding: utf-8 -*-
"""[v345 2026-11-22] 跨实例协作（S8-P0）：入站暂存表

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md §2
  docs/specs/spec-tenant-model-2026-11-17/spec-w1-inbound-hold-2026-11-22.md

内容:
  ``collab_inbound_hold``：策略 action=hold 时暂存的入站原始报文
  （holding → replayed / discarded / expired）。DDL 与
  ``meta/schemas/collab_inbound_hold.yaml`` 同构，由
  ``sync_schema --check --against snapshot`` 兜底防漂移。

幂等: CREATE TABLE/INDEX IF NOT EXISTS。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v345__inbound_hold'

TABLE = 'collab_inbound_hold'

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS collab_inbound_hold (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id INTEGER,
    peer_message_id VARCHAR(128),
    uid VARCHAR(40),
    object_type VARCHAR(64),
    doc_version INTEGER DEFAULT 0,
    payload TEXT,
    payload_hash VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'holding'
        CHECK (status IN ('holding', 'replayed', 'discarded', 'expired')),
    reason VARCHAR(200),
    received_at DATETIME,
    expires_at DATETIME,
    replayed_at DATETIME,
    last_error TEXT,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

INDEXES = (
    ('uq_inbound_hold_message',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_inbound_hold_message '
     'ON collab_inbound_hold(tenant_id, connection_id, peer_message_id)'),
    ('idx_inbound_hold_expiry',
     'CREATE INDEX IF NOT EXISTS idx_inbound_hold_expiry '
     'ON collab_inbound_hold(status, expires_at)'),
    ('idx_inbound_hold_uid_version',
     'CREATE INDEX IF NOT EXISTS idx_inbound_hold_uid_version '
     'ON collab_inbound_hold(uid, doc_version)'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _index_names(conn: sqlite3.Connection) -> set:
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}


def migrate_conn(conn) -> bool:
    """在既有连接上执行 v345（不 commit / 不 close）。"""
    try:
        conn.execute(TABLE_DDL)
        for _name, ddl in INDEXES:
            conn.execute(ddl)
        print('[v345] 完成：%s 与 3 个索引就绪' % TABLE)
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v345] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify_conn(conn) -> bool:
    """在既有连接上校验 v345（不 close）。"""
    if not _table_exists(conn, TABLE):
        print('[v345 verify] FAIL: 缺表 %s' % TABLE)
        return False
    existing = _index_names(conn)
    missing = [name for name, _ddl in INDEXES if name not in existing]
    if missing:
        print('[v345 verify] FAIL: 缺索引 %s' % ', '.join(missing))
        return False
    print('[v345 verify] OK')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v345 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
