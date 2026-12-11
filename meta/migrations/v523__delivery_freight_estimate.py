# -*- coding: utf-8 -*-
"""v523 —— 发运侧运费估算三字段（P2-a）。

依据 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md
  §6:288-292（P2-a：delivery 补运费估算字段，只读/可选）。

内容:
  ① deliveries 增加 chargeable_weight / trip_count / estimated_freight_amount；
  ② 不回填（历史单据无估算依据，保持 NULL）；
  ③ 不写入任何过账逻辑：估算值只供事前控制，结算以 freight_order 为准。

幂等: 列存在即跳过。
回滚: 新增列可空且旧代码不读，保留不阻断。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v523__delivery_freight_estimate'

DELIVERY_TABLE = 'deliveries'

COLUMNS = (
    ('chargeable_weight', 'NUMERIC(18,3)'),
    ('trip_count', 'INTEGER'),
    ('estimated_freight_amount', 'NUMERIC(18,4)'),
)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _add_columns(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, DELIVERY_TABLE):
        print('[v523] [SKIP] %s 不存在（先跑建表）' % DELIVERY_TABLE)
        return 0
    added = 0
    for column, ddl_type in COLUMNS:
        if _has_column(conn, DELIVERY_TABLE, column):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (DELIVERY_TABLE, column, ddl_type))
        added += 1
    return added


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v523] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60, isolation_level=None)
    try:
        print('[v523] 开始: 发运运费估算三字段')
        conn.execute('BEGIN IMMEDIATE')
        added = _add_columns(conn)
        print('[v523] %s 新增列: %d' % (DELIVERY_TABLE, added))
        conn.execute('COMMIT')
        print('[v523] 完成')
        return True
    except Exception:
        try:
            conn.execute('ROLLBACK')
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v523 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        missing = [column for column, _ in COLUMNS
                   if not _has_column(conn, DELIVERY_TABLE, column)]
        if missing:
            print('[v523 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        print('[v523 verify] OK')
        return True
    finally:
        conn.close()