# -*- coding: utf-8 -*-
"""[v447 2026-12-04] 合同版本：发布期规则快照列（M3 / TBD-6）

依据:
  docs/specs/spec-rule-model-scope-2026-12-03.md v1.3 §9.8 M3-10
  meta/schemas/contract_version.yaml（rule_snapshot: json, nullable）

范围:
  contract_versions.rule_snapshot TEXT（JSON）
  —— 记录发布时使用的条款规则键/版本/命中结果/所需条款编码，
     发布后不可变，用于事后复现 explain。

说明:
  全新库由 generated_schema.sql 直接建列，本迁移检测到列已存在即 SKIP；
  存量库由本迁移 ADD COLUMN。

幂等:
  PRAGMA table_info 检测；列存在则跳过。

回滚:
  SQLite 不支持 DROP COLUMN（旧版本），回滚为空操作并提示。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v447__contract_version_rule_snapshot'
TABLE = 'contract_versions'
COLUMN = 'rule_snapshot'


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=10)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone() is not None


def _column_exists(conn, table, column):
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v447] 开始: contract_versions.rule_snapshot')
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, TABLE):
            print('[v447] SKIP: 表 %s 不存在' % TABLE)
            return True
        if _column_exists(conn, TABLE, COLUMN):
            print('[v447] SKIP: %s.%s 已存在' % (TABLE, COLUMN))
            return True
        conn.execute('ALTER TABLE %s ADD COLUMN %s TEXT' % (TABLE, COLUMN))
        conn.commit()
        print('[v447] ADD: %s.%s TEXT' % (TABLE, COLUMN))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        ok = _table_exists(conn, TABLE) and _column_exists(conn, TABLE, COLUMN)
    finally:
        conn.close()
    print('[v447] %s: %s.%s' % ('PASS' if ok else 'FAIL', TABLE, COLUMN))
    return ok


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v447] 回滚为空操作（SQLite 不支持 DROP COLUMN）')
    return True


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(Path(target))
    verify(Path(target))