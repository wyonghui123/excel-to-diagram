# -*- coding: utf-8 -*-
"""[v333 2026-11-21] 跨实例入站：change_events 增来源实例码

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
  §12.13 防回环（S5）

内容（只加 1 列，不存 message_id / uid / 版本）:
  ``origin_instance_code``：产生本次变更的实例码；空 = 本地产生。
  调度器据此不回发给来源对端（``echo_suppressed``）。

幂等: 列已存在时跳过；表不存在返回 None（待消息中心建表后重试）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v333__change_event_origin'

TABLE = 'change_events'

COLUMNS = (
    ('origin_instance_code', 'VARCHAR(8)'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)}


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v333] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v333] SKIP: %s 不存在（待消息中心建表）' % TABLE)
            return None
        existing = _columns(conn)
        conn.execute('BEGIN')
        added = []
        for name, ddl in COLUMNS:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, name, ddl))
            added.append(name)
        conn.commit()
        print('[v333] 完成，新增列: %s' % (', '.join(added) or '无（已存在）'))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v333 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v333 verify] SKIP: 表不存在')
            return True
        existing = _columns(conn)
        missing = [name for name, _ddl in COLUMNS if name not in existing]
        if missing:
            print('[v333 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        print('[v333 verify] OK')
        return True
    finally:
        conn.close()
