# -*- coding: utf-8 -*-
"""v505 —— 红冲唯一约束 + 异常队列单据维度。

依据: docs/specs/spec-reversal-exception-hardening-2026-12-11.md
      §4 P0-1 / P1-1、§5 迁移表。

背景:
  1. customer_invoices.reversal_of_invoice_id 旧索引非唯一 → 同一原单可红冲多次；
  2. receipts 是 deliveries 的只读视图（object_type: view），红冲原单列的真实
     物理列是 deliveries.reversal_of_id，旧库在该列无唯一约束
     → 同一交付单可重复红冲；
  3. hu_exceptions 缺 doc_type/doc_id，enqueue 去重只能靠 payload 内字段，
     跨单据的同类失败会被合并成 1 行（HU 场景外 doc_id 不在列上）。

做法:
  ① 删除旧的非唯一索引 idx_customer_invoice_reversal_of（避免新旧并存）；
  ② 重复数据闸门：同一 tenant_id + 原单 ID 出现多行直接 raise（fail-loud，
     列出前 5 组），不自动保留 —— 重复冲销是账务事实，必须人工裁决；
  ③ 建 2 个部分唯一索引，列序与 schema_generator.generate_create_index
     生成口径逐字一致（租户表唯一索引 tenant_id 前导）；
  ④ hu_exceptions 补 doc_type TEXT / doc_id INTEGER（可空，PRAGMA 守卫）。

幂等: 索引带 IF NOT EXISTS、列存在即跳过，重复执行终态一致。
回滚: 只回滚索引形态（新索引 DROP + 旧非唯一索引重建）；doc_type/doc_id
      两列保留（可空，旧代码不受影响；旧版 SQLite 不支持 DROP COLUMN）。
"""

import sqlite3

MIGRATION_NAME = 'v505__reversal_unique_and_hu_exception_doc'

CUSTOMER_INVOICE_TABLE = 'customer_invoices'
DELIVERY_TABLE = 'deliveries'
EXC_TABLE = 'hu_exceptions'

OLD_CUSTOMER_INVOICE_INDEX = 'idx_customer_invoice_reversal_of'

#: 与 generate_create_index 输出逐字一致（测试 #1 直接比对）。
DDL_CUSTOMER_INVOICE = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_reversal_of '
    'ON customer_invoices(tenant_id, reversal_of_invoice_id) '
    'WHERE reversal_of_invoice_id IS NOT NULL'
)
DDL_DELIVERY = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_reversal_of '
    'ON deliveries(tenant_id, reversal_of_id) '
    'WHERE reversal_of_id IS NOT NULL'
)

#: (表, 引用的原单列, 建索引 DDL)
REVERSAL_INDEXES = (
    (CUSTOMER_INVOICE_TABLE, 'reversal_of_invoice_id', DDL_CUSTOMER_INVOICE),
    (DELIVERY_TABLE, 'reversal_of_id', DDL_DELIVERY),
)

EXC_COLUMNS = (('doc_type', 'TEXT'), ('doc_id', 'INTEGER'))


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,)).fetchone()
    return row is not None


def _column_exists(conn, table, column):
    if not _table_exists(conn, table):
        return False
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _index_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
        (name,)).fetchone()
    return row is not None


def _find_duplicates(conn, table, column):
    """返回前 5 组 (tenant_id, 原单 ID, 行数)。"""
    return conn.execute(
        'SELECT tenant_id, {0}, COUNT(*) AS c FROM {1} '
        'WHERE {0} IS NOT NULL GROUP BY tenant_id, {0} '
        'HAVING COUNT(*) > 1 LIMIT 5'.format(column, table)).fetchall()


def _ensure_hu_exception_doc_columns(conn):
    if not _table_exists(conn, EXC_TABLE):
        return False
    for column, decl in EXC_COLUMNS:
        if not _column_exists(conn, EXC_TABLE, column):
            conn.execute(
                'ALTER TABLE %s ADD COLUMN %s %s'
                % (EXC_TABLE, column, decl))
    return True


def migrate_conn(conn):
    """conn 级迁移入口（SQLite / PG compat 通用）。"""
    try:
        print('[v505] 开始: 红冲唯一约束 + hu_exceptions 单据维度')
        conn.execute('BEGIN')

        if _index_exists(conn, OLD_CUSTOMER_INVOICE_INDEX):
            conn.execute('DROP INDEX IF EXISTS %s' % OLD_CUSTOMER_INVOICE_INDEX)

        for table, column, _ddl in REVERSAL_INDEXES:
            if not _column_exists(conn, table, column):
                continue
            dups = _find_duplicates(conn, table, column)
            if dups:
                conn.rollback()
                raise RuntimeError(
                    '红冲重复数据未清理: {0} {1}'.format(table, dups))

        created = []
        for table, column, ddl in REVERSAL_INDEXES:
            if not _column_exists(conn, table, column):
                print('[v505] [SKIP] %s.%s 不存在，跳过索引' % (table, column))
                continue
            conn.execute(ddl)
            created.append(table)

        docs_added = _ensure_hu_exception_doc_columns(conn)
        conn.commit()
        print('[v505] 完成: 唯一索引 %s；hu_exceptions 列 %s'
              % (', '.join(created), '已补齐' if docs_added else '表不存在'))
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn):
    """conn 级校验入口（SQLite / PG compat 通用）。"""
    for table, column, ddl in REVERSAL_INDEXES:
        if not _column_exists(conn, table, column):
            print('[v505 verify] [SKIP] %s.%s 不存在' % (table, column))
            continue
        index_name = ddl.split(' IF NOT EXISTS ', 1)[1].split(' ON ', 1)[0]
        if not _index_exists(conn, index_name):
            print('[v505 verify] FAIL: 缺索引 %s' % index_name)
            return False
        unique = None
        for row in conn.execute('PRAGMA index_list(%s)' % table).fetchall():
            if row[1] == index_name:
                unique = row[2]
                break
        if unique != 1:
            print('[v505 verify] FAIL: %s 非唯一' % index_name)
            return False
        if _find_duplicates(conn, table, column):
            print('[v505 verify] FAIL: %s 仍存在重复红冲' % table)
            return False
    checks = {'reversal_indexes': True}
    if _table_exists(conn, EXC_TABLE):
        checks['hu_exception_doc_columns'] = all(
            _column_exists(conn, EXC_TABLE, column)
            for column, _decl in EXC_COLUMNS)
    ok = all(checks.values())
    print('[v505 verify] %s %s' % ('OK' if ok else 'FAIL', checks))
    return ok


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def downgrade_conn(conn):
    """conn 级回滚入口（SQLite / PG compat 通用）。"""
    try:
        print('[v505] 回滚: 恢复旧非唯一索引，doc_type/doc_id 列保留')
        for _table, _column, ddl in REVERSAL_INDEXES:
            index_name = ddl.split(' IF NOT EXISTS ', 1)[1].split(' ON ', 1)[0]
            conn.execute('DROP INDEX IF EXISTS %s' % index_name)
        if _column_exists(conn, CUSTOMER_INVOICE_TABLE, 'reversal_of_invoice_id'):
            conn.execute(
                'CREATE INDEX IF NOT EXISTS %s ON %s(reversal_of_invoice_id)'
                % (OLD_CUSTOMER_INVOICE_INDEX, CUSTOMER_INVOICE_TABLE))
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def downgrade(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return downgrade_conn(conn)
    finally:
        conn.close()


upgrade = migrate