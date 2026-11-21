# -*- coding: utf-8 -*-
"""v326 - 寻源授标产出「采购合同」的结构扩展

依据: docs/specs/spec-supplier-sourcing-p0-impl-2026-11-21/spec.md §16.1

变更:
  1. `supplier_negotiations.award_outcome` CHECK 扩展为 po / price_only / contract
     （SQLite 不支持改 CHECK，按 建新表 → 复制 → 换名 重建，保留 AUTOINCREMENT 与索引）。
  2. `purchase_contracts.source_negotiation_id INTEGER`（授标来源谈判）。
  3. `purchase_contract_lines.source_response_line_id INTEGER`（授标来源响应行）。
  4. 唯一索引 `uq_purchase_contract_line_source`：一条响应行最多生成一条合同行（幂等护栏）。
  5. 索引 `idx_contract_source_negotiation`。

全部幂等：重复执行只打印 [SKIP]。
"""

import os
import sqlite3

MIGRATION_NAME = 'v326__supplier_sourcing_contract'

NEGOTIATION_TABLE = 'supplier_negotiations'
CONTRACT_TABLE = 'purchase_contracts'
CONTRACT_LINE_TABLE = 'purchase_contract_lines'

_OLD_CHECK = "CHECK (award_outcome IN ('po', 'price_only'))"
_NEW_CHECK = "CHECK (award_outcome IN ('po', 'price_only', 'contract'))"

NEGOTIATION_INDEXES = (
    ('idx_sn_status_due',
     'CREATE INDEX IF NOT EXISTS idx_sn_status_due '
     'ON supplier_negotiations(status, due_at)'),
    ('idx_sn_requisition',
     'CREATE INDEX IF NOT EXISTS idx_sn_requisition '
     'ON supplier_negotiations(requisition_id)'),
    ('idx_sn_parent',
     'CREATE INDEX IF NOT EXISTS idx_sn_parent '
     'ON supplier_negotiations(parent_negotiation_id)'),
    ('idx_sn_buyer',
     'CREATE INDEX IF NOT EXISTS idx_sn_buyer '
     'ON supplier_negotiations(tenant_id, buyer_user_id, status)'),
)

EXTRA_INDEXES = (
    ('idx_contract_source_negotiation',
     'CREATE INDEX IF NOT EXISTS idx_contract_source_negotiation '
     'ON purchase_contracts(source_negotiation_id)'),
    ('uq_purchase_contract_line_source',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_contract_line_source '
     'ON purchase_contract_lines(source_response_line_id) '
     'WHERE source_response_line_id IS NOT NULL'),
)


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def _columns(conn, table):
    return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]


def _add_column(conn, table, column, ddl_type):
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 %s 不存在，跳过列 %s' % (table, column))
        return False
    if column in _columns(conn, table):
        print('  - [SKIP] %s.%s 已存在' % (table, column))
        return False
    conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl_type))
    print('  + [NEW] %s.%s' % (table, column))
    return True


def _rebuild_negotiations(conn):
    """把 award_outcome CHECK 从两值扩展到三值。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (NEGOTIATION_TABLE,)).fetchone()
    if not row:
        print('  - [SKIP] %s 不存在，跳过 CHECK 扩展' % NEGOTIATION_TABLE)
        return False
    old_sql = row[0] or ''
    if 'contract' in old_sql:
        print('  - [SKIP] award_outcome 已含 contract')
        return False
    if _OLD_CHECK not in old_sql:
        print('  - [SKIP] 未匹配到旧 CHECK，跳过重建（请人工确认）')
        return False

    new_sql = old_sql.replace(_OLD_CHECK, _NEW_CHECK, 1)
    tmp_table = NEGOTIATION_TABLE + '_v326'
    new_sql = new_sql.replace(
        'CREATE TABLE IF NOT EXISTS %s' % NEGOTIATION_TABLE,
        'CREATE TABLE %s' % tmp_table, 1)
    new_sql = new_sql.replace(
        'CREATE TABLE %s' % NEGOTIATION_TABLE,
        'CREATE TABLE %s' % tmp_table, 1)
    if tmp_table not in new_sql:
        print('  - [SKIP] 建表语句无法重写，跳过重建')
        return False

    old_cols = _columns(conn, NEGOTIATION_TABLE)
    conn.execute(new_sql)
    new_cols = _columns(conn, tmp_table)
    common = [col for col in old_cols if col in new_cols]
    quoted = ', '.join('"%s"' % col for col in common)
    conn.execute('INSERT INTO %s (%s) SELECT %s FROM %s'
                 % (tmp_table, quoted, quoted, NEGOTIATION_TABLE))
    conn.execute('DROP TABLE %s' % NEGOTIATION_TABLE)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (tmp_table, NEGOTIATION_TABLE))
    for _name, ddl in NEGOTIATION_INDEXES:
        conn.execute(ddl)
    print('  + [NEW] award_outcome CHECK 扩展为 po / price_only / contract')
    return True


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

def migrate(db_path, skip_backup=False):
    print('[v326] 寻源授标合同结构扩展')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute('PRAGMA foreign_keys = OFF')
        _rebuild_negotiations(conn)
        _add_column(conn, CONTRACT_TABLE, 'source_negotiation_id', 'INTEGER')
        _add_column(conn, CONTRACT_LINE_TABLE, 'source_response_line_id', 'INTEGER')
        for name, ddl in EXTRA_INDEXES:
            target = CONTRACT_LINE_TABLE if 'line' in name else CONTRACT_TABLE
            if _table_exists(conn, target):
                conn.execute(ddl)
                print('  + [OK] 索引 %s' % name)
            else:
                print('  - [SKIP] 表 %s 不存在，跳过索引 %s' % (target, name))
        conn.commit()
        print('[v326] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(db_path):
        return {'ok': False, 'error': 'db not found'}
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        checks = {'negotiation_table': _table_exists(conn, NEGOTIATION_TABLE)}
        if checks['negotiation_table']:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (NEGOTIATION_TABLE,)).fetchone()
            checks['award_outcome_contract'] = bool(
                row and 'contract' in (row[0] or ''))
        checks['contract_source_column'] = (
            'source_negotiation_id' in _columns(conn, CONTRACT_TABLE)
            if _table_exists(conn, CONTRACT_TABLE) else False)
        checks['contract_line_source_column'] = (
            'source_response_line_id' in _columns(conn, CONTRACT_LINE_TABLE)
            if _table_exists(conn, CONTRACT_LINE_TABLE) else False)
        checks['unique_source_line'] = bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='uq_purchase_contract_line_source'").fetchone())
        return {'ok': all(checks.values()), 'checks': checks}
    finally:
        conn.close()


def rollback(db_path):
    """回滚：删新增索引（列与 CHECK 采用向后兼容保留，SQLite 删列风险高）。"""
    if not os.path.exists(db_path):
        return False
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        for name, _ddl in EXTRA_INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        conn.commit()
        print('[v326 rollback] 已删除新增索引（列与 CHECK 保留）')
        return True
    finally:
        conn.close()
