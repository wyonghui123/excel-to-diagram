# -*- coding: utf-8 -*-
"""v529 —— 供应商发票行运费计费行反查键（P2-e）。

依据 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md
  §7 D3（必须同时定义计费来源与发票反查）：「发票反查」半条。

内容:
  ① vendor_invoice_lines 增加 freight_match_key（仅运费/附加费行填写）；
  ② 不回填：历史行无计费来源，保持 NULL ⇒ 过账链路按空键跳过；
  ③ 不写金额逻辑：过账只按该键把发票行回指到 freight_order_lines，
     计费金额仍以运费单 rate 冻结值为准。

幂等: 列存在即跳过。
回滚: 新增列可空且旧代码不读，保留不阻断。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v529__vendor_invoice_freight_match_key'

LINE_TABLE = 'vendor_invoice_lines'

COLUMNS = (
    ('freight_match_key', 'VARCHAR(64)'),
)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _add_columns(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, LINE_TABLE):
        print('[v529] [SKIP] %s 不存在（先跑建表）' % LINE_TABLE)
        return 0
    added = 0
    for column, ddl_type in COLUMNS:
        if _has_column(conn, LINE_TABLE, column):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (LINE_TABLE, column, ddl_type))
        added += 1
    return added


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v529] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60, isolation_level=None)
    try:
        print('[v529] 开始: 供应商发票行运费计费行反查键')
        conn.execute('BEGIN IMMEDIATE')
        added = _add_columns(conn)
        print('[v529] %s 新增列: %d' % (LINE_TABLE, added))
        conn.execute('COMMIT')
        print('[v529] 完成')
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
        print('[v529 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        missing = [column for column, _ in COLUMNS
                   if not _has_column(conn, LINE_TABLE, column)]
        if missing:
            print('[v529 verify] FAIL: 缺列 %s' % ', '.join(missing))
            return False
        print('[v529 verify] OK')
        return True
    finally:
        conn.close()