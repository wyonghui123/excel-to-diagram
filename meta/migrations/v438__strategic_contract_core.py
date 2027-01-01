# -*- coding: utf-8 -*-
"""[v438 2026-12-03] 战略合同域 W0：11 表 + 56 索引

依据:
  docs/specs/spec-strategic-contract-2026-12-03.md v1.2 §3 / §4 / §11
  meta/schemas/contract*.yaml（唯一事实源）

范围:
  contract_types              战略合同类型（配置对象）
  contract_clauses            合同条款库（clause_code + version_no 版本化）
  contract_templates          合同模板头
  contract_template_versions  模板版本（正文附件 + 生效区间）
  contract_template_clauses   模板版本条款清单
  contracts                   战略合同主档
  contract_versions           合同版本（发布后不可变）
  contract_clause_snapshots   合同版本条款快照（只读）
  contract_revisions          修订单（四类分流）
  contract_links              与运营对象的挂接关系
  contract_obligations        合同义务 / 里程碑
  56 个索引（唯一索引均带 tenant_id；两条 partial unique index 保留 WHERE 子句）。

DDL 与 meta/schemas/generated_schema.sql 逐字一致（由 sync_schema --generate 产出）。

幂等:
  CREATE TABLE/INDEX IF NOT EXISTS；重复执行安全。

回滚:
  删 56 个索引后删 11 张表；全部为本次新建，无数据迁移。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v438__strategic_contract_core'

# 按外键依赖顺序排列（被引用表在前）
TABLES = (
    'contract_types',
    'contract_clauses',
    'contract_templates',
    'contract_template_versions',
    'contract_template_clauses',
    'contracts',
    'contract_versions',
    'contract_clause_snapshots',
    'contract_revisions',
    'contract_links',
    'contract_obligations',
)

# 与 meta/schemas/generated_schema.sql 逐字一致
TABLE_DDL = {
    'contract_types': """
CREATE TABLE IF NOT EXISTS contract_types (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    category VARCHAR(20) NOT NULL DEFAULT 'sales',
    allow_release INTEGER NOT NULL DEFAULT 0,
    requires_signature INTEGER NOT NULL DEFAULT 1,
    default_template_id INTEGER,
    approval_route_id INTEGER,
    number_sequence_id INTEGER,
    required_clause_codes TEXT DEFAULT '[]',
    renewal_remind_days INTEGER NOT NULL DEFAULT 60,
    auto_renew INTEGER NOT NULL DEFAULT 0,
    renewal_term_months INTEGER DEFAULT 12,
    obligation_enabled INTEGER NOT NULL DEFAULT 0,
    retention_years INTEGER NOT NULL DEFAULT 10,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)
""",
    'contract_clauses': """
CREATE TABLE IF NOT EXISTS contract_clauses (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clause_code VARCHAR(40) NOT NULL,
    title VARCHAR(200) NOT NULL,
    category_code VARCHAR(40),
    body_text TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    mandatory INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'contract_templates': """
CREATE TABLE IF NOT EXISTS contract_templates (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    contract_type_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    current_version_id INTEGER,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (contract_type_id) REFERENCES contract_types(id)
)
""",
    'contract_template_versions': """
CREATE TABLE IF NOT EXISTS contract_template_versions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    attachment_id INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    published_at DATETIME,
    published_by INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (template_id) REFERENCES contract_templates(id),
    FOREIGN KEY (attachment_id) REFERENCES attachments(id)
)
""",
    'contract_template_clauses': """
CREATE TABLE IF NOT EXISTS contract_template_clauses (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_version_id INTEGER NOT NULL,
    clause_id INTEGER NOT NULL,
    clause_version_no INTEGER,
    required INTEGER NOT NULL DEFAULT 0,
    sort_no INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (template_version_id) REFERENCES contract_template_versions(id),
    FOREIGN KEY (clause_id) REFERENCES contract_clauses(id)
)
""",
    'contracts': """
CREATE TABLE IF NOT EXISTS contracts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no VARCHAR(40) NOT NULL,
    title VARCHAR(240) NOT NULL,
    contract_type_id INTEGER NOT NULL,
    counterparty_type VARCHAR(20) NOT NULL,
    customer_id INTEGER,
    supplier_id INTEGER,
    counterparty_name VARCHAR(200),
    org_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    currency_id INTEGER NOT NULL,
    amount REAL DEFAULT 0,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(24) NOT NULL DEFAULT 'draft',
    current_version_id INTEGER,
    source_template_version_id INTEGER,
    previous_contract_id INTEGER,
    source_system VARCHAR(40),
    external_ref VARCHAR(80),
    signature_required INTEGER NOT NULL DEFAULT 1,
    archived_at DATETIME,
    terminated_at DATETIME,
    terminated_reason VARCHAR(400),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_type_id) REFERENCES contract_types(id),
    FOREIGN KEY (customer_id) REFERENCES parties(id),
    FOREIGN KEY (supplier_id) REFERENCES parties(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (owner_id) REFERENCES users(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)
""",
    'contract_versions': """
CREATE TABLE IF NOT EXISTS contract_versions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    revision_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    main_attachment_id INTEGER NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    change_summary VARCHAR(400),
    published_at DATETIME,
    published_by INTEGER,
    signed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id),
    FOREIGN KEY (main_attachment_id) REFERENCES attachments(id)
)
""",
    'contract_clause_snapshots': """
CREATE TABLE IF NOT EXISTS contract_clause_snapshots (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    clause_id INTEGER NOT NULL,
    clause_code VARCHAR(40) NOT NULL,
    clause_version_no INTEGER NOT NULL,
    title VARCHAR(200) NOT NULL,
    body_text TEXT NOT NULL,
    is_mandatory INTEGER NOT NULL DEFAULT 0,
    deviation_level VARCHAR(12) NOT NULL DEFAULT 'none',
    text_hash VARCHAR(64) NOT NULL,
    accepted_by INTEGER,
    accepted_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (version_id) REFERENCES contract_versions(id),
    FOREIGN KEY (clause_id) REFERENCES contract_clauses(id)
)
""",
    'contract_revisions': """
CREATE TABLE IF NOT EXISTS contract_revisions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    revision_type VARCHAR(24) NOT NULL,
    from_version_id INTEGER,
    to_version_id INTEGER,
    payload_json TEXT,
    reason VARCHAR(400) NOT NULL,
    effective_date DATETIME NOT NULL,
    requested_by INTEGER NOT NULL,
    approved_by INTEGER,
    approved_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    applied_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id)
)
""",
    'contract_links': """
CREATE TABLE IF NOT EXISTS contract_links (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    target_bo VARCHAR(40) NOT NULL,
    target_id INTEGER NOT NULL,
    link_role VARCHAR(24) NOT NULL DEFAULT 'execution',
    synced_version_id INTEGER,
    sync_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    sync_error VARCHAR(400),
    sync_attempts INTEGER NOT NULL DEFAULT 0,
    last_synced_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id),
    FOREIGN KEY (synced_version_id) REFERENCES contract_versions(id)
)
""",
    'contract_obligations': """
CREATE TABLE IF NOT EXISTS contract_obligations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    obligation_type VARCHAR(24) NOT NULL,
    title VARCHAR(240) NOT NULL,
    due_date DATETIME NOT NULL,
    amount REAL,
    responsible_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    source_snapshot_id INTEGER,
    completed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id),
    FOREIGN KEY (source_snapshot_id) REFERENCES contract_clause_snapshots(id)
)
""",
}

# 与 meta/schemas/generated_schema.sql 逐字一致（56 条）
INDEX_DDL = (
    'CREATE INDEX IF NOT EXISTS idx_contracts_org_id ON contracts(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_currency_id ON contracts(currency_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_no ON contracts(tenant_id, contract_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_external_ref ON contracts(tenant_id, source_system, external_ref) WHERE external_ref is not null',
    'CREATE INDEX IF NOT EXISTS idx_contracts_type ON contracts(contract_type_id)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_effective_to ON contracts(effective_to)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_customer ON contracts(customer_id)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_supplier ON contracts(supplier_id)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_previous ON contracts(previous_contract_id)',
    'CREATE INDEX IF NOT EXISTS idx_contracts_tenant ON contracts(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contracts_uid ON contracts(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_clause ON contract_clauses(tenant_id, clause_code, version_no)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clauses_status ON contract_clauses(status)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clauses_category ON contract_clauses(category_code)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clauses_tenant ON contract_clauses(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_clause_snapshot ON contract_clause_snapshots(tenant_id, version_id, clause_code)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clause_snapshots_clause ON contract_clause_snapshots(clause_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clause_snapshots_tenant ON contract_clause_snapshots(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_clause_snapshots_uid ON contract_clause_snapshots(uid)',
    'CREATE INDEX IF NOT EXISTS idx_contract_links_contract_id ON contract_links(contract_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_link ON contract_links(tenant_id, contract_id, target_bo, target_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_links_target ON contract_links(target_bo, target_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_links_sync_status ON contract_links(sync_status)',
    'CREATE INDEX IF NOT EXISTS idx_contract_links_tenant ON contract_links(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_links_uid ON contract_links(uid)',
    'CREATE INDEX IF NOT EXISTS idx_contract_obligations_contract ON contract_obligations(contract_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_obligations_due ON contract_obligations(status, due_date)',
    'CREATE INDEX IF NOT EXISTS idx_contract_obligations_type ON contract_obligations(obligation_type)',
    'CREATE INDEX IF NOT EXISTS idx_contract_obligations_tenant ON contract_obligations(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_obligations_uid ON contract_obligations(uid)',
    'CREATE INDEX IF NOT EXISTS idx_contract_revisions_contract ON contract_revisions(contract_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_revisions_status ON contract_revisions(status)',
    'CREATE INDEX IF NOT EXISTS idx_contract_revisions_type ON contract_revisions(revision_type)',
    'CREATE INDEX IF NOT EXISTS idx_contract_revisions_tenant ON contract_revisions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_revisions_uid ON contract_revisions(uid)',
    'CREATE INDEX IF NOT EXISTS idx_contract_templates_type ON contract_templates(contract_type_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_templates_status ON contract_templates(status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_contract_templates_code ON contract_templates(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_contract_templates_tenant ON contract_templates(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_template_clause ON contract_template_clauses(tenant_id, template_version_id, clause_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_template_clauses_sort ON contract_template_clauses(template_version_id, sort_no)',
    'CREATE INDEX IF NOT EXISTS idx_contract_template_clauses_tenant ON contract_template_clauses(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_template_version ON contract_template_versions(tenant_id, template_id, version_no)',
    'CREATE INDEX IF NOT EXISTS idx_contract_template_versions_attachment ON contract_template_versions(attachment_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_template_versions_status ON contract_template_versions(status)',
    'CREATE INDEX IF NOT EXISTS idx_contract_template_versions_tenant ON contract_template_versions(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_contract_types_category ON contract_types(category)',
    'CREATE INDEX IF NOT EXISTS idx_contract_types_status ON contract_types(status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_contract_types_code ON contract_types(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_contract_types_tenant ON contract_types(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_version ON contract_versions(tenant_id, contract_id, version_no)',
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_version_published ON contract_versions(tenant_id, contract_id) WHERE status = 'published'",
    'CREATE INDEX IF NOT EXISTS idx_contract_versions_status ON contract_versions(status)',
    'CREATE INDEX IF NOT EXISTS idx_contract_versions_tenant ON contract_versions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_versions_uid ON contract_versions(uid)',
)

INDEX_NAMES = tuple(ddl.split('INDEX IF NOT EXISTS ', 1)[1].split(' ', 1)[0]
                    for ddl in INDEX_DDL)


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


# --------------------------------------------------------------------- tables

def _do_tables(conn):
    for table in TABLES:
        existed = _table_exists(conn, table)
        conn.execute(TABLE_DDL[table])
        print('[v438] %s: %s' % ('SKIP' if existed else 'CREATE', table))
    # 已建库补列：编号序列绑定字段（首发 DDL 遗漏，v441 取号依赖）
    if (not _column_exists(conn, 'contract_types', 'number_sequence_id')):
        conn.execute('ALTER TABLE contract_types ADD COLUMN number_sequence_id INTEGER')
        print('[v438] ALTER: contract_types ADD number_sequence_id')
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    print('[v438] 索引: %d 条就绪' % len(INDEX_NAMES))


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    """在已打开连接上建表建索引（双后端 / 测试复用，本函数负责提交）。"""
    print('[v438] 开始: 战略合同域（11 表 + 56 索引）')
    conn.execute('PRAGMA foreign_keys = ON')
    _do_tables(conn)
    conn.commit()
    print('[v438] 完成: %s' % ', '.join(TABLES))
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
    for table in TABLES:
        if not _table_exists(conn, table):
            problems.append('缺少表 %s' % table)
    for index in INDEX_NAMES:
        if not _index_exists(conn, index):
            problems.append('缺少索引 %s' % index)

    if problems:
        for problem in problems:
            print('[v438] FAIL: %s' % problem)
        return False
    print('[v438] PASS: 11 表 / 56 索引齐备')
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
    print('[v438] 开始回滚: 删索引 / 11 表')
    for index in reversed(INDEX_NAMES):
        if _index_exists(conn, index):
            conn.execute('DROP INDEX IF EXISTS %s' % index)
            print('[v438] DROP: 索引 %s' % index)
    for table in reversed(TABLES):
        if _table_exists(conn, table):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
            print('[v438] DROP: 表 %s' % table)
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