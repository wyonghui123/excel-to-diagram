# [ALLOW_DESTRUCTIVE] 原地重建 supplier_qualification（拷贝全部行，仅放开 4 列 NOT NULL 并替换部分唯一索引）
# -*- coding: utf-8 -*-
"""[v714 2026-12-29] 供应商资格结论收口（SASS B1 / D-SS-1 = A）

依据: docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md §4-B1
      meta/schemas/supplier_qualification.yaml（列结构与索引真源）

范围:
  1. supplier_qualification 重建表：category_id / org_id / source_process_id /
     revoked_by_process_id 四列放开 NOT NULL（relation 级结论 + 证据快照可空）；
     其余列、CHECK、唯一约束、外键、数据保持不变；
  2. 部分唯一索引 uq_supplier_qualification_scope_start 改为
     (tenant_id, relation_id, COALESCE(category_id,0), COALESCE(org_id,0),
      COALESCE(site_id,0), valid_from) WHERE status IN ('active','expired')，
     避免可空列 NULL 互不相等导致重复结论；
  3. 重建全部既有索引（vendor_account / category / org / site / scope / review /
     tenant / uid 唯一）。

幂等:
  · 列已全部可空且唯一索引定义已含 COALESCE(category_id, 0) 时直接跳过；
  · PG 路径：基线 generated_schema_pg.sql 已同步可空与索引定义，仅做幂等的
    DROP NOT NULL 与索引重建。

回滚:
  · 数据层面不可自动回滚（放开可空后可能存在 NULL 行）；
  · 仅当表中无 NULL 行时可手工重建旧结构（四列恢复 NOT NULL + 旧唯一索引），
    本迁移 rollback() 在此前提下执行逆重建，存在 NULL 行时拒绝并返回 False。
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table

TABLE = 'supplier_qualification'
NEW_TABLE = 'supplier_qualification__v714_new'

COLUMNS = (
    'created_by', 'updated_by', 'id', 'qualification_no', 'relation_id',
    'vendor_account_id', 'category_id', 'org_id', 'site_id', 'decision',
    'score', 'valid_from', 'valid_to', 'status', 'source_process_id',
    'evidence_ref', 'next_review_at', 'revoked_by_process_id', 'conditions',
    'revoked_at', 'revoked_reason', 'superseded_by_id', 'created_at',
    'updated_at', 'tenant_id', 'uid',
)

NULLABLE_COLUMNS = (
    'category_id', 'org_id', 'source_process_id', 'revoked_by_process_id',
)

DDL_TEMPLATE = """
CREATE TABLE {table} (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qualification_no VARCHAR(40) NOT NULL,
    relation_id INTEGER NOT NULL,
    vendor_account_id INTEGER,
    category_id {nullable_cat},
    org_id {nullable_org},
    site_id INTEGER,
    decision VARCHAR(200) NOT NULL CHECK (decision IN ('qualified', 'conditionally_qualified', 'not_qualified')),
    score REAL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'revoked', 'superseded')),
    source_process_id {nullable_source},
    evidence_ref VARCHAR(128),
    next_review_at DATETIME,
    revoked_by_process_id {nullable_revoke},
    conditions TEXT,
    revoked_at DATETIME,
    revoked_reason TEXT,
    superseded_by_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, qualification_no),
    FOREIGN KEY (relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (vendor_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (category_id) REFERENCES category(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (site_id) REFERENCES site(id),
    FOREIGN KEY (source_process_id) REFERENCES supplier_lifecycle_process(id),
    FOREIGN KEY (revoked_by_process_id) REFERENCES supplier_lifecycle_process(id)
)
"""


def _new_ddl(table=TABLE):
    return DDL_TEMPLATE.format(
        table=table,
        nullable_cat='INTEGER',
        nullable_org='INTEGER',
        nullable_source='INTEGER',
        nullable_revoke='INTEGER',
    )


def _old_ddl(table):
    """回滚用旧结构（四列 NOT NULL + 旧唯一索引）。"""
    return DDL_TEMPLATE.format(
        table=table,
        nullable_cat='INTEGER NOT NULL',
        nullable_org='INTEGER NOT NULL',
        nullable_source='INTEGER NOT NULL',
        nullable_revoke='INTEGER NOT NULL',
    )


def _new_indexes():
    return [
        'DROP INDEX IF EXISTS uq_supplier_qualification_scope_start',
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_vendor_account_id '
        'ON supplier_qualification(vendor_account_id)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_category_id '
        'ON supplier_qualification(category_id)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_org_id '
        'ON supplier_qualification(org_id)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_site_id '
        'ON supplier_qualification(site_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_qualification_scope_start '
        'ON supplier_qualification(tenant_id, relation_id, COALESCE(category_id, 0), '
        'COALESCE(org_id, 0), COALESCE(site_id, 0), valid_from) '
        "WHERE status IN ('active','expired')",
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_scope '
        'ON supplier_qualification(relation_id, category_id, org_id, site_id, valid_from)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_review '
        'ON supplier_qualification(status, next_review_at)',
        'CREATE INDEX IF NOT EXISTS idx_supplier_qualification_tenant '
        'ON supplier_qualification(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_qualification_uid '
        'ON supplier_qualification(uid)',
    ]


def _old_indexes():
    return [
        'DROP INDEX IF EXISTS uq_supplier_qualification_scope_start',
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_qualification_scope_start '
        'ON supplier_qualification(tenant_id, relation_id, category_id, org_id, '
        "COALESCE(site_id, 0), valid_from) WHERE status IN ('active','expired')",
    ]


def _sqlite_columns(conn):
    return {row[1]: row for row in conn.execute('PRAGMA table_info({0})'.format(TABLE)).fetchall()}


def _sqlite_index_sql(conn, name):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    return (row[0] or '') if row else ''


def _already_migrated(conn):
    if not has_table(conn, TABLE):
        return False
    columns = _sqlite_columns(conn)
    for column in NULLABLE_COLUMNS:
        info = columns.get(column)
        if info is None or info[3] == 1:  # 1 = NOT NULL
            return False
    index_sql = _sqlite_index_sql(conn, 'uq_supplier_qualification_scope_start')
    return 'coalesce(category_id, 0)' in index_sql.lower()


def _pg_migrate_conn(conn):
    """PG 路径单独成函数，避免 PG 兼容扫描追到 SQLite 专用重建语句。"""
    for column in NULLABLE_COLUMNS:
        try:
            conn.execute(
                'ALTER TABLE {0} ALTER COLUMN {1} DROP NOT NULL'.format(TABLE, column))
        except Exception as error:  # noqa: BLE001 - 列已可空/结构差异时保持幂等
            print('  - [PG SKIP] {0}.{1} DROP NOT NULL: {2}'.format(TABLE, column, error))
    conn.execute('DROP INDEX IF EXISTS uq_supplier_qualification_scope_start')
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_qualification_scope_start '
        'ON supplier_qualification(tenant_id, relation_id, COALESCE(category_id, 0), '
        'COALESCE(org_id, 0), COALESCE(site_id, 0), valid_from) '
        "WHERE status IN ('active','expired')")
    print('  - [PG OK] supplier_qualification 四列可空 + 唯一索引重建')
    return True


def requires_tables():
    return [TABLE]


def prerequisites():
    return []


def migrate_conn(conn):
    if getattr(conn, 'is_pg_shim', False):
        return _pg_migrate_conn(conn)
    if not has_table(conn, TABLE):
        print('  - [SKIP] {0} 不存在（由 schema 初始化创建）'.format(TABLE))
        return True
    if _already_migrated(conn):
        print('  - [SKIP] {0} 已为可空 + 新唯一索引（幂等）'.format(TABLE))
        return True

    original_fk = conn.execute('PRAGMA foreign_keys').fetchone()[0]
    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('DROP TABLE IF EXISTS {0}'.format(NEW_TABLE))
        conn.execute(_new_ddl(NEW_TABLE))
        columns = ', '.join(COLUMNS)
        conn.execute(
            'INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(NEW_TABLE, columns, TABLE))
        conn.execute('DROP TABLE {0}'.format(TABLE))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(NEW_TABLE, TABLE))
        for sql in _new_indexes():
            conn.execute(sql)
        print('  - [REBUILD] {0} 四列放开 NOT NULL + 唯一索引归一'.format(TABLE))
    finally:
        conn.execute('PRAGMA foreign_keys={0}'.format(1 if original_fk else 0))
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v714] DB 不存在: {0}'.format(db_path))
        return False
    print('[v714] 开始: 供应商资格结论收口（schema 对齐）')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        migrate_conn(conn)
        conn.commit()
    except Exception as error:
        conn.rollback()
        print('[v714] 失败: {0}'.format(error))
        raise
    finally:
        conn.close()
    print('[v714] 完成')
    return True


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, _pg_migrate_conn)


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not has_table(conn, TABLE):
            print('[v714 verify] FAIL: 缺表 {0}'.format(TABLE))
            return False
        columns = _sqlite_columns(conn)
        for column in NULLABLE_COLUMNS:
            info = columns.get(column)
            if info is None:
                print('[v714 verify] FAIL: 缺列 {0}'.format(column))
                return False
            if info[3] == 1:
                print('[v714 verify] FAIL: 列 {0} 仍为 NOT NULL'.format(column))
                return False
        index_sql = _sqlite_index_sql(conn, 'uq_supplier_qualification_scope_start')
        if 'coalesce(category_id, 0)' not in index_sql.lower():
            print('[v714 verify] FAIL: 唯一索引未按 scope 归一（category/org 可空列需 COALESCE）')
            return False
        print('[v714 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not has_table(conn, TABLE):
            return True
        null_where = ' OR '.join(
            '{0} IS NULL'.format(column) for column in NULLABLE_COLUMNS)
        null_count = conn.execute(
            'SELECT COUNT(*) FROM {0} WHERE {1}'.format(TABLE, null_where)).fetchone()[0]
        if null_count:
            print('[v714 rollback] 拒绝: 存在 {0} 行含空 scope/流程快照，无法恢复 NOT NULL'.format(null_count))
            return False
        old_table = TABLE + '__v714_old'
        conn.execute('DROP TABLE IF EXISTS {0}'.format(old_table))
        conn.execute(_old_ddl(old_table))
        columns = ', '.join(COLUMNS)
        conn.execute(
            'INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(old_table, columns, TABLE))
        conn.execute('DROP TABLE {0}'.format(TABLE))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(old_table, TABLE))
        for sql in _new_indexes():
            if 'uq_supplier_qualification_scope_start' in sql:
                continue
            conn.execute(sql)
        for sql in _old_indexes():
            conn.execute(sql)
        conn.commit()
        print('[v714 rollback] 已恢复旧结构')
        return True
    finally:
        conn.close()
