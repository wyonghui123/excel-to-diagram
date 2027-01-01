# -*- coding: utf-8 -*-
"""[v317 2026-11-20] 交付签收差异配置字段

依据:
  docs/specs/spec-platform-case-2026-11-19/spec.md §11.4
  docs/specs/spec-platform-case-2026-11-19/tasks.md K7a

范围:
  `type_definitions` 增量 4 列（交付类型配置，scope_bo='delivery'）:
    · tolerance_qty      REAL    DEFAULT 0    绝对数量容差
    · tolerance_pct      REAL    DEFAULT 0    比例容差（0-100）
    · backorder_policy   VARCHAR DEFAULT 'ask' 欠交策略 create/close/ask
    · claim_window_days  INTEGER DEFAULT 30   索赔窗口天数

不做:
  · 不新增 `delivery_lines.variance_reason`（v303 已建，本迁移只校验存在）；
  · 不改其他表 / 不写种子 / 不 import 业务服务（migration_runner 按文件名排序）。

幂等:
  `PRAGMA table_info(type_definitions)` 判列，已存在则 [SKIP]，重复执行不 ALTER。

回滚:
  SQLite 不支持 DROP COLUMN（兼容旧版本），本迁移为纯增量列，回滚不删列。
"""

import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v317__delivery_discrepancy_config'

TYPE_TABLE = 'type_definitions'
LINE_TABLE = 'delivery_lines'

#: (column, ddl) —— 与 meta/schemas/type_definition.yaml 新增字段对应
COLUMNS = (
    ('tolerance_qty', 'REAL DEFAULT 0'),
    ('tolerance_pct', 'REAL DEFAULT 0'),
    ('backorder_policy', "VARCHAR(16) DEFAULT 'ask'"),
    ('claim_window_days', 'INTEGER DEFAULT 30'),
)

#: v303 已提供，本迁移仅校验（不新增）
VARIANCE_REASON_COLUMN = 'variance_reason'


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str):
    return set(_ms_table_columns(conn, table))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    print('[v317] 开始: 交付差异配置字段')
    if not _table_exists(conn, TYPE_TABLE):
        print('  - %s 不存在, 跳过' % TYPE_TABLE)
        print('[v317] 完成（无表可改）')
        return True
    existing = _columns(conn, TYPE_TABLE)
    for column, ddl in COLUMNS:
        if column in existing:
            print('  - [SKIP] %s.%s 已存在' % (TYPE_TABLE, column))
            continue
        conn.execute(
            'ALTER TABLE %s ADD COLUMN %s %s' % (TYPE_TABLE, column, ddl))
        print('  - [NEW] %s.%s %s' % (TYPE_TABLE, column, ddl))
    print('[v317] 完成')
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v317] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v317] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify_conn(conn: sqlite3.Connection) -> bool:
    ok = True
    if not _table_exists(conn, TYPE_TABLE):
        print('[v317 verify] FAIL: 缺表 %s' % TYPE_TABLE)
        return False
    columns = _columns(conn, TYPE_TABLE)
    for column, _ddl in COLUMNS:
        if column in columns:
            print('  - [OK] %s.%s' % (TYPE_TABLE, column))
        else:
            print('  - [MISS] %s.%s' % (TYPE_TABLE, column))
            ok = False

    if not _table_exists(conn, LINE_TABLE):
        print('  - [MISS] 缺表 %s' % LINE_TABLE)
        ok = False
    elif VARIANCE_REASON_COLUMN in _columns(conn, LINE_TABLE):
        print('  - [OK] %s.%s（v303 提供）' % (LINE_TABLE, VARIANCE_REASON_COLUMN))
    else:
        print('  - [MISS] %s.%s（应由 v303 提供）'
              % (LINE_TABLE, VARIANCE_REASON_COLUMN))
        ok = False

    print('[v317 verify]', 'PASS' if ok else 'FAIL')
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v317 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn: sqlite3.Connection) -> bool:
    print('[v317 rollback] v317 为增量列迁移，回滚不删列')
    return True


def rollback(db_path) -> bool:
    print('[v317 rollback] v317 为增量列迁移，回滚不删列')
    return True


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
