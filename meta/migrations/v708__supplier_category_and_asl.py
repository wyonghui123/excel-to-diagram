# [ALLOW_DESTRUCTIVE] rollback 删除本迁移新建的三张品类/授权表（新表为空，无存量数据）
# -*- coding: utf-8 -*-
"""[v708 2026-12-05] 供应商分类与品类（P0）。

依据: docs/superpowers/specs/2026-12-05-supplier-category-spec.md §3 / §6.1

内容:
  1. 新建 supplier_categories（采购品类树，独立主数据）。
  2. 新建 vendor_categories（供应商 × 品类授权 / ASL，唯一授权真源）。
  3. 新建 vendor_category_authorization_events（提交时授权结论，append-only）。
  4. item_groups 增加 supplier_category_id（可空 FK；物料组 → 采购品类唯一映射）。
  5. vendor_accounts 增加 supplier_type（可空，无默认值；旧行 NULL = 未分类）。
  6. 建全部查询/唯一索引。

无存量回填：新表为空；新增两列均可空且无默认值，旧行读不受影响。

回滚:
  删除本迁移新建的索引与三张新表；item_groups / vendor_accounts 新增列保留
  （旧 SQLite 不支持 DROP COLUMN，且列可空无副作用）。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    all_index_names,
    has_table,
    migrate_ddl,
    table_columns,
)

MIGRATION_NAME = 'v708__supplier_category_and_asl'

SUPPLIER_CATEGORY_TABLE = 'supplier_categories'
VENDOR_CATEGORY_TABLE = 'vendor_categories'
AUTH_EVENT_TABLE = 'vendor_category_authorization_events'

CREATE_SUPPLIER_CATEGORIES = """
CREATE TABLE IF NOT EXISTS supplier_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    parent_id INTEGER,
    path VARCHAR(500) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    category_type VARCHAR(200) NOT NULL CHECK (category_type IN ('direct', 'indirect', 'service', 'capex')),
    is_contract_required INTEGER NOT NULL DEFAULT 0,
    is_temporary_vendor_allowed INTEGER NOT NULL DEFAULT 1,
    category_manager_employee_id INTEGER,
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES supplier_categories(id)
)
""".strip()

CREATE_VENDOR_CATEGORIES = """
CREATE TABLE IF NOT EXISTS vendor_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    vendor_relation_id INTEGER NOT NULL,
    supplier_category_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'suspended', 'expired', 'revoked', 'rejected')),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    source VARCHAR(200) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'sourcing', 'qualification', 'temporary_grant', 'import')),
    is_preferred INTEGER NOT NULL DEFAULT 0,
    status_reason VARCHAR(500),
    approved_by INTEGER,
    approved_at DATETIME,
    remark VARCHAR(500),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (vendor_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (supplier_category_id) REFERENCES supplier_categories(id)
)
""".strip()

CREATE_AUTH_EVENTS = """
CREATE TABLE IF NOT EXISTS vendor_category_authorization_events (
    id INTEGER PRIMARY KEY,
    vendor_relation_id INTEGER NOT NULL,
    supplier_category_id INTEGER,
    asl_id INTEGER,
    decision VARCHAR(200) NOT NULL CHECK (decision IN ('allow', 'deny')),
    reason_code VARCHAR(64),
    gate_mode VARCHAR(200) NOT NULL CHECK (gate_mode IN ('off', 'warn', 'enforce')),
    as_of DATETIME NOT NULL,
    document_type VARCHAR(40) NOT NULL,
    document_id INTEGER,
    document_no VARCHAR(64),
    document_line_id INTEGER,
    item_id INTEGER,
    org_id INTEGER,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""".strip()

#: 既有表新增列：(表, 列, 列定义)
NEW_COLUMNS = (
    ('item_groups', 'supplier_category_id', 'INTEGER'),
    ('vendor_accounts', 'supplier_type', 'VARCHAR(32)'),
)

#: 索引：名称 -> SQL（全部幂等）
INDEXES = (
    ('uq_supplier_category_code',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_category_code '
     'ON supplier_categories(tenant_id, code)'),
    ('idx_supplier_category_parent',
     'CREATE INDEX IF NOT EXISTS idx_supplier_category_parent '
     'ON supplier_categories(parent_id)'),
    ('idx_supplier_category_status_type',
     'CREATE INDEX IF NOT EXISTS idx_supplier_category_status_type '
     'ON supplier_categories(status, category_type)'),
    ('idx_supplier_category_path',
     'CREATE INDEX IF NOT EXISTS idx_supplier_category_path '
     'ON supplier_categories(path)'),
    ('idx_supplier_categories_name',
     'CREATE INDEX IF NOT EXISTS idx_supplier_categories_name '
     'ON supplier_categories(name)'),
    ('idx_supplier_categories_tenant',
     'CREATE INDEX IF NOT EXISTS idx_supplier_categories_tenant '
     'ON supplier_categories(tenant_id)'),
    ('ux_supplier_categories_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_categories_uid '
     'ON supplier_categories(uid)'),
    ('idx_item_group_supplier_category',
     'CREATE INDEX IF NOT EXISTS idx_item_group_supplier_category '
     'ON item_groups(supplier_category_id)'),
    ('idx_vendor_categories_supplier_category_id',
     'CREATE INDEX IF NOT EXISTS idx_vendor_categories_supplier_category_id '
     'ON vendor_categories(supplier_category_id)'),
    ('uq_vendor_category_relation_category',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_category_relation_category '
     'ON vendor_categories(tenant_id, vendor_relation_id, supplier_category_id)'),
    ('idx_vendor_category_category_status',
     'CREATE INDEX IF NOT EXISTS idx_vendor_category_category_status '
     'ON vendor_categories(supplier_category_id, status)'),
    ('idx_vendor_category_relation_status',
     'CREATE INDEX IF NOT EXISTS idx_vendor_category_relation_status '
     'ON vendor_categories(vendor_relation_id, status)'),
    ('idx_vendor_category_status_valid_to',
     'CREATE INDEX IF NOT EXISTS idx_vendor_category_status_valid_to '
     'ON vendor_categories(status, valid_to)'),
    ('idx_vendor_category_status_preferred',
     'CREATE INDEX IF NOT EXISTS idx_vendor_category_status_preferred '
     'ON vendor_categories(status, is_preferred)'),
    ('idx_vendor_categories_tenant',
     'CREATE INDEX IF NOT EXISTS idx_vendor_categories_tenant '
     'ON vendor_categories(tenant_id)'),
    ('idx_vc_auth_event_vendor_category_asof',
     'CREATE INDEX IF NOT EXISTS idx_vc_auth_event_vendor_category_asof '
     'ON vendor_category_authorization_events(vendor_relation_id, supplier_category_id, as_of)'),
    ('idx_vc_auth_event_document',
     'CREATE INDEX IF NOT EXISTS idx_vc_auth_event_document '
     'ON vendor_category_authorization_events(document_type, document_no)'),
    ('idx_vc_auth_event_created_at',
     'CREATE INDEX IF NOT EXISTS idx_vc_auth_event_created_at '
     'ON vendor_category_authorization_events(created_at)'),
    ('idx_vendor_category_authorization_events_tenant',
     'CREATE INDEX IF NOT EXISTS idx_vendor_category_authorization_events_tenant '
     'ON vendor_category_authorization_events(tenant_id)'),
)

NEW_TABLES = (
    SUPPLIER_CATEGORY_TABLE,
    VENDOR_CATEGORY_TABLE,
    AUTH_EVENT_TABLE,
)


def requires_tables():
    return ['item_groups', 'vendor_accounts']


def prerequisites():
    return []


def migrate_conn(conn):
    """在已打开连接上执行建表/加列/建索引（幂等；SQLite/PG 通用）。"""
    for table, ddl in (
        (SUPPLIER_CATEGORY_TABLE, CREATE_SUPPLIER_CATEGORIES),
        (VENDOR_CATEGORY_TABLE, CREATE_VENDOR_CATEGORIES),
        (AUTH_EVENT_TABLE, CREATE_AUTH_EVENTS),
    ):
        if has_table(conn, table):
            print('    - [SKIP] 表已存在 %s' % table)
            continue
        conn.execute(migrate_ddl(conn, ddl))
        print('    - [NEW] 表 %s' % table)

    for table, column, ddl in NEW_COLUMNS:
        if column in table_columns(conn, table):
            print('    - [SKIP] 列已存在 %s.%s' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
        print('    - [NEW] %s.%s' % (table, column))

    for name, sql in INDEXES:
        conn.execute(sql)
        print('    - [INDEX] %s' % name)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v708] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        for table in requires_tables():
            if not has_table(conn, table):
                print('[v708] %s 不存在，请先执行 schema 同步' % table)
                return False
        migrate_conn(conn)
        conn.commit()
        print('[v708] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v708] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify_conn(conn) -> bool:
    ok = True
    for table in NEW_TABLES:
        if not has_table(conn, table):
            print('[v708 verify] FAIL: 表缺失 %s' % table)
            ok = False
    for table, column, _ddl in NEW_COLUMNS:
        if column not in table_columns(conn, table):
            print('[v708 verify] FAIL: 列缺失 %s.%s' % (table, column))
            ok = False
    existing_indexes = set(all_index_names(conn))
    for name, _sql in INDEXES:
        if name not in existing_indexes:
            print('[v708 verify] FAIL: 索引缺失 %s' % name)
            ok = False
    print('[v708 verify]', 'PASS' if ok else 'FAIL')
    return ok


def rollback_conn(conn) -> bool:
    for name, _sql in INDEXES:
        conn.execute('DROP INDEX IF EXISTS %s' % name)
    for table in (AUTH_EVENT_TABLE, VENDOR_CATEGORY_TABLE, SUPPLIER_CATEGORY_TABLE):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v708 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v708 rollback] 完成（item_groups / vendor_accounts 新增列保留，可空无副作用）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v708 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v708 供应商分类与品类')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)
