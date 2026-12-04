# -*- coding: utf-8 -*-
"""[RF 手持 M2/T10 2026-12-04] RF 轻量埋点表（v452）。

表: rf_telemetry_events
  独立技术表，不进入业务 schema / 租户菜单建模；
  90 天保留由 ``meta.services.rf_telemetry_service.purge_expired`` 机会式清理。

索引:
  - uq_rf_telemetry_event (tenant_id, event_id)  客户端重试幂等
  - ix_rf_telemetry_type_created (event_type, created_at)  按类型看趋势
  - ix_rf_telemetry_created (created_at)  保留期删除
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

TABLE = 'rf_telemetry_events'

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS rf_telemetry_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id VARCHAR(64) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    user_id VARCHAR(64),
    event_type VARCHAR(40) NOT NULL,
    props_json TEXT,
    client_ts INTEGER,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_rf_telemetry_event '
    'ON rf_telemetry_events(tenant_id, event_id)',
    'CREATE INDEX IF NOT EXISTS ix_rf_telemetry_type_created '
    'ON rf_telemetry_events(event_type, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_rf_telemetry_created '
    'ON rf_telemetry_events(created_at)',
)

INDEX_NAMES = (
    'uq_rf_telemetry_event',
    'ix_rf_telemetry_type_created',
    'ix_rf_telemetry_created',
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone() is not None


def _index_exists(conn, index):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
        [index]).fetchone() is not None


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v452] 开始: RF 埋点表（1 表 + 3 索引）')
    conn = _connect(db_path)
    try:
        existed = _table_exists(conn, TABLE)
        conn.execute(TABLE_DDL)
        print('[v452] %s: %s' % ('SKIP' if existed else 'CREATE', TABLE))
        for ddl in INDEX_DDL:
            conn.execute(ddl)
        conn.commit()
        print('[v452] 完成: %s' % TABLE)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, TABLE):
            problems.append('缺少表 %s' % TABLE)
        for index in INDEX_NAMES:
            if not _index_exists(conn, index):
                problems.append('缺少索引 %s' % index)
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v452] FAIL: %s' % problem)
        return False
    print('[v452] PASS: 1 表 / 3 索引齐备')
    return True


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v452] 开始回滚: 删索引 / 1 表')
    conn = _connect(db_path)
    try:
        for index in reversed(INDEX_NAMES):
            if _index_exists(conn, index):
                conn.execute('DROP INDEX IF EXISTS %s' % index)
                print('[v452] DROP: 索引 %s' % index)
        if _table_exists(conn, TABLE):
            conn.execute('DROP TABLE IF EXISTS %s' % TABLE)
            print('[v452] DROP: 表 %s' % TABLE)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(Path(target))
    verify(Path(target))