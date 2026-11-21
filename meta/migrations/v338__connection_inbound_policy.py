# -*- coding: utf-8 -*-
"""[v338 2026-11-21] 跨实例协作（S7）：连接级入站协议参数列

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
  §12.18 连接级入站协议参数（S7.A）

内容（只加 1 列，不建新表）:
  ``integration_connection.inbound_policy`` TEXT：JSON 对象，空 = 未配置
  （运行期完全沿用 S6 判定）。闭集与默认值见 ``meta/core/collab_policy.py``。

幂等: 表不存在跳过；列已存在跳过。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v338__connection_inbound_policy'

TABLE = 'integration_connection'
COLUMN = 'inbound_policy'
DDL = 'TEXT'


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v338] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.execute('BEGIN')
        if not _table_exists(conn, TABLE):
            print('[v338] SKIP: %s 不存在' % TABLE)
            conn.commit()
            return True
        if COLUMN in _columns(conn, TABLE):
            print('[v338] SKIP: %s.%s 已存在' % (TABLE, COLUMN))
            conn.commit()
            return True
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, COLUMN, DDL))
        conn.commit()
        print('[v338] 完成：%s.%s 已新增' % (TABLE, COLUMN))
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
        print('[v338 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v338 verify] SKIP: %s 不存在' % TABLE)
            return True
        if COLUMN not in _columns(conn, TABLE):
            print('[v338 verify] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
            return False
        print('[v338 verify] OK')
        return True
    finally:
        conn.close()
