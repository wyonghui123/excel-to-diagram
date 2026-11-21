# -*- coding: utf-8 -*-
"""[v332 2026-11-21] 跨实例连接级门禁：integration_connection 增对端与范围

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
  §12.10 连接级门禁（单一事实）

内容:
  1. ``peer_instance_code``：对端实例码；空 = 非跨实例连接；
  2. ``exchange_scope``：允许的 object_type 列表（只能收窄）；
  3. 部分唯一索引：同一 tenant 下启用中的对端实例码唯一。
     **不新增 allow_inbound / allow_outbound**：方向权限的唯一事实是
     ``direction``（与 ``enabled`` 相乘），避免三个开关互相矛盾。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v332__integration_connection_peer'

TABLE = 'integration_connection'

COLUMNS = (
    ('peer_instance_code', 'VARCHAR(8)'),
    ('exchange_scope', 'TEXT'),
)

INDEXES = (
    ('uq_integration_connection_peer',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_integration_connection_peer '
     'ON integration_connection(tenant_id, peer_instance_code) '
     'WHERE peer_instance_code IS NOT NULL AND enabled = 1'),
)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _columns(conn):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}


def migrate(db_path, skip_backup=True) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v332] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v332] SKIP: %s 不存在' % TABLE)
            return None
        existing = _columns(conn)
        conn.execute('BEGIN')
        added = []
        for name, ddl in COLUMNS:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, name, ddl))
            added.append(name)
        for _name, sql in INDEXES:
            conn.execute(sql)
        conn.commit()
        print('[v332] 完成，新增列: %s' % (', '.join(added) or '无（已存在）'))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v332 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v332 verify] SKIP: 表不存在')
            return True
        existing = _columns(conn)
        missing = [name for name, _ddl in COLUMNS if name not in existing]
        if missing:
            print('[v332 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        missing_indexes = [name for name, _sql in INDEXES if name not in indexes]
        if missing_indexes:
            print('[v332 verify] FAIL: 缺索引 %s' % ', '.join(missing_indexes))
            return False
        return True
    finally:
        conn.close()
