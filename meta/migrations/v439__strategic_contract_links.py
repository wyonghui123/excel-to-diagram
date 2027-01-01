# -*- coding: utf-8 -*-
"""[v439 2026-12-03] 战略合同域 W0：运营合同挂接战略合同

依据:
  docs/specs/spec-strategic-contract-2026-12-03.md v1.2 §4.10 / §11.1
  meta/schemas/sales_contract.yaml / purchase_contract.yaml

范围:
  sales_contracts.strategic_contract_id    销售合同 → 战略合同（可空）
  purchase_contracts.strategic_contract_id 采购合同 → 战略合同（可空）
  idx_sales_contract_strategic / idx_purchase_contract_strategic

说明:
  SQLite 无法对既有表 ALTER TABLE ADD FOREIGN KEY；YAML 中声明的
  `relations: purchase_contract_to_strategic_contract` 仅在全新库由
  sync_schema 建表时体现，存量库由应用层校验维护引用完整性。
  全新库两列已含于 generated_schema.sql，本迁移检测到列存在即 SKIP。

幂等:
  PRAGMA table_info 检测列；CREATE INDEX IF NOT EXISTS。

回滚:
  删两个索引；SQLite ≥ 3.35 时 DROP COLUMN，否则保留空列（无数据影响）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v439__strategic_contract_links'

COLUMNS = (
    # (table, column, index)
    ('sales_contracts', 'strategic_contract_id', 'idx_sales_contract_strategic'),
    ('purchase_contracts', 'strategic_contract_id', 'idx_purchase_contract_strategic'),
)


# --------------------------------------------------------------------- helpers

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


def _column_exists(conn, table, column):
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


# --------------------------------------------------------------------- upgrade

def _do_upgrade(conn):
    for table, column, index in COLUMNS:
        if not _table_exists(conn, table):
            print('[v439] SKIP: 表 %s 不存在' % table)
            continue
        if _column_exists(conn, table, column):
            print('[v439] SKIP: %s.%s 已存在' % (table, column))
        else:
            conn.execute('ALTER TABLE %s ADD COLUMN %s INTEGER'
                         % (table, column))
            print('[v439] ALTER: %s ADD %s' % (table, column))
        conn.execute('CREATE INDEX IF NOT EXISTS %s ON %s(%s)'
                     % (index, table, column))
        print('[v439] INDEX: %s' % index)


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    """在已打开连接上加挂接列与索引（双后端 / 测试复用，本函数负责提交）。"""
    print('[v439] 开始: 运营合同挂接战略合同')
    _do_upgrade(conn)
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
    for table, column, index in COLUMNS:
        if not _table_exists(conn, table):
            problems.append('缺少表 %s' % table)
            continue
        if not _column_exists(conn, table, column):
            problems.append('缺少列 %s.%s' % (table, column))
        if not _index_exists(conn, index):
            problems.append('缺少索引 %s' % index)

    if problems:
        for problem in problems:
            print('[v439] FAIL: %s' % problem)
        return False
    print('[v439] PASS: 2 列 / 2 索引齐备')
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
    print('[v439] 开始回滚: 删索引 / 挂接列')
    for table, column, index in reversed(COLUMNS):
        if _index_exists(conn, index):
            conn.execute('DROP INDEX IF EXISTS %s' % index)
            print('[v439] DROP: 索引 %s' % index)
        if _table_exists(conn, table) and _column_exists(conn, table, column):
            try:
                conn.execute('ALTER TABLE %s DROP COLUMN %s'
                             % (table, column))
                print('[v439] DROP: 列 %s.%s' % (table, column))
            except sqlite3.OperationalError:
                print('[v439] WARN: SQLite 不支持 DROP COLUMN，保留空列 %s.%s'
                      % (table, column))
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