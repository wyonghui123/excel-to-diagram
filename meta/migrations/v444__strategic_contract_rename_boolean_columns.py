# -*- coding: utf-8 -*-
"""[v444 2026-12-03] 战略合同域：布尔列统一 `is_` 前缀（LINT-6）

依据:
  docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §13.1 / §16
  meta/tools/lint_metamodel.py LINT-6（boolean 字段必须以 is_ 前缀）
  meta/schemas/contract.yaml / contract_type.yaml / contract_clause.yaml /
  contract_template_clause.yaml

范围:
  contract_types.allow_release            → is_allow_release
  contract_types.requires_signature       → is_signature_required
  contract_types.auto_renew               → is_auto_renew
  contract_types.obligation_enabled       → is_obligation_enabled
  contracts.signature_required            → is_signature_required
  contract_clauses.mandatory              → is_mandatory
  contract_template_clauses.required      → is_required

说明:
  v438 / v440 保持冻结（历史迁移已执行，不就地修改）；
  全新库由 generated_schema.sql 直接建新列名，本迁移检测到旧列不存在即 SKIP。
  存量库由本迁移前向重命名，保证新旧库收敛到同一列名。

幂等:
  PRAGMA table_info 检测；仅当「旧列存在且新列不存在」时 RENAME COLUMN。

回滚:
  反向重命名（新列 → 旧列），同样幂等。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v444__strategic_contract_rename_boolean_columns'

COLUMNS = (
    # (table, old_column, new_column)
    ('contract_types', 'allow_release', 'is_allow_release'),
    ('contract_types', 'requires_signature', 'is_signature_required'),
    ('contract_types', 'auto_renew', 'is_auto_renew'),
    ('contract_types', 'obligation_enabled', 'is_obligation_enabled'),
    ('contracts', 'signature_required', 'is_signature_required'),
    ('contract_clauses', 'mandatory', 'is_mandatory'),
    ('contract_template_clauses', 'required', 'is_required'),
)


# --------------------------------------------------------------------- helpers

def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=10)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone() is not None


def _column_exists(conn, table, column):
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


# --------------------------------------------------------------------- upgrade

def _do_rename(conn, table, source, target):
    if not _table_exists(conn, table):
        print('[v444] SKIP: 表 %s 不存在' % table)
        return
    if not _column_exists(conn, table, source):
        if _column_exists(conn, table, target):
            print('[v444] SKIP: %s.%s 已是新列名' % (table, target))
        else:
            print('[v444] SKIP: %s.%s 不存在' % (table, source))
        return
    if _column_exists(conn, table, target):
        print('[v444] WARN: %s 同时存在 %s / %s，跳过' %
              (table, source, target))
        return
    conn.execute('ALTER TABLE %s RENAME COLUMN %s TO %s'
                 % (table, source, target))
    print('[v444] RENAME: %s.%s → %s' % (table, source, target))


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    """在已打开连接上重命名布尔列为 is_ 前缀（双后端 / 测试复用，本函数负责提交）。"""
    print('[v444] 开始: 布尔列统一 is_ 前缀')
    for table, old_column, new_column in COLUMNS:
        _do_rename(conn, table, old_column, new_column)
    conn.commit()
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------------- verify

def verify_conn(conn) -> bool:
    problems = []
    for table, old_column, new_column in COLUMNS:
        if not _table_exists(conn, table):
            problems.append('缺少表 %s' % table)
            continue
        if not _column_exists(conn, table, new_column):
            problems.append('缺少新列 %s.%s' % (table, new_column))
        if _column_exists(conn, table, old_column):
            problems.append('旧列仍存在 %s.%s' % (table, old_column))

    if problems:
        for problem in problems:
            print('[v444] FAIL: %s' % problem)
        return False
    print('[v444] PASS: 7 列已统一为 is_ 前缀')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


# ------------------------------------------------------------------- downgrade

def downgrade_conn(conn) -> bool:
    print('[v444] 开始回滚: is_ 列名还原')
    for table, old_column, new_column in reversed(COLUMNS):
        _do_rename(conn, table, new_column, old_column)
    conn.commit()
    return True


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return downgrade_conn(conn)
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