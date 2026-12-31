# -*- coding: utf-8 -*-
"""[v437 2026-12-03] 平台级电子签署（7 表 + 26 索引）

依据:
  docs/specs/spec-platform-e-signature-2026-12-03.md §2.1-§2.8
  docs/specs/plan-e-signature-impl-2026-12-03.md M0

范围:
  signature_providers          服务商配置（租户级）
  signature_requests           签署请求（头）
  signature_participants       参与方
  signature_tasks              签署任务
  signature_documents          签署文件版本与哈希
  signature_events             事件流（append-only 唯一事实源）
  signature_evidence_bundles   证据包
  26 个索引（唯一索引均带 tenant_id）；不动任何既有表，不新增码表。

DDL 与 meta/schemas/generated_schema.sql 逐字一致（由 sync_schema --generate 产出）。

幂等:
  CREATE TABLE/INDEX IF NOT EXISTS；重复执行安全。

回滚:
  删 26 个索引后删 7 张表；全部为本次新建，无数据迁移。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v437__e_signature'

TABLES = (
    'signature_providers',
    'signature_requests',
    'signature_participants',
    'signature_tasks',
    'signature_documents',
    'signature_events',
    'signature_evidence_bundles',
)

# 与 meta/schemas/generated_schema.sql 逐字一致
TABLE_DDL = {
    'signature_documents': """
CREATE TABLE IF NOT EXISTS signature_documents (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL DEFAULT 1,
    source_attachment_id INTEGER NOT NULL,
    file_name VARCHAR(300) NOT NULL,
    mime_type VARCHAR(100),
    sha256_before VARCHAR(64),
    sha256_after VARCHAR(64),
    signed_attachment_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    page_count INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'signature_events': """
CREATE TABLE IF NOT EXISTS signature_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    task_id INTEGER,
    provider_id INTEGER,
    event_type VARCHAR(40) NOT NULL,
    provider_event_id VARCHAR(128),
    source VARCHAR(20) NOT NULL DEFAULT 'platform',
    occurred_at DATETIME NOT NULL,
    payload_json TEXT,
    payload_hash VARCHAR(64),
    prev_hash VARCHAR(64),
    event_hash VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'signature_evidence_bundles': """
CREATE TABLE IF NOT EXISTS signature_evidence_bundles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    attachment_id INTEGER,
    manifest_json TEXT,
    sha256 VARCHAR(64),
    generated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'signature_participants': """
CREATE TABLE IF NOT EXISTS signature_participants (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    role VARCHAR(20) NOT NULL,
    party_type VARCHAR(20) NOT NULL,
    party_ref_id INTEGER,
    display_name VARCHAR(100) NOT NULL,
    email VARCHAR(200),
    mobile VARCHAR(40),
    auth_level VARCHAR(20) NOT NULL DEFAULT 'none',
    order_no INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'signature_providers': """
CREATE TABLE IF NOT EXISTS signature_providers (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(100) NOT NULL,
    adapter VARCHAR(60) NOT NULL,
    endpoint VARCHAR(300),
    credential_ref VARCHAR(200),
    capabilities_json TEXT,
    compliance_json TEXT,
    region VARCHAR(20) NOT NULL DEFAULT 'CN',
    deployment VARCHAR(20) NOT NULL DEFAULT 'cloud',
    is_active INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'signature_requests': """
CREATE TABLE IF NOT EXISTS signature_requests (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no VARCHAR(32) NOT NULL,
    scene VARCHAR(60) NOT NULL,
    origin VARCHAR(20) NOT NULL DEFAULT 'platform',
    business_object_type VARCHAR(60) NOT NULL,
    business_object_id INTEGER NOT NULL,
    provider_id INTEGER,
    provider_request_id VARCHAR(128),
    subject VARCHAR(200) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    auth_level_required VARCHAR(20) NOT NULL DEFAULT 'none',
    expires_at DATETIME,
    submitted_at DATETIME,
    completed_at DATETIME,
    idempotency_key VARCHAR(64),
    requested_by VARCHAR(80),
    remark VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
    'signature_tasks': """
CREATE TABLE IF NOT EXISTS signature_tasks (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    participant_id INTEGER NOT NULL,
    document_id INTEGER NOT NULL,
    action VARCHAR(20) NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    provider_task_id VARCHAR(128),
    access_token_hash VARCHAR(64),
    token_expires_at DATETIME,
    sent_at DATETIME,
    viewed_at DATETIME,
    signed_at DATETIME,
    declined_at DATETIME,
    decline_reason VARCHAR(200),
    sign_ip VARCHAR(64),
    sign_user_agent VARCHAR(300),
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""",
}

INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_document '
    'ON signature_documents(tenant_id, request_id, source_attachment_id, version_no)',
    'CREATE INDEX IF NOT EXISTS ix_signature_document_source '
    'ON signature_documents(source_attachment_id)',
    'CREATE INDEX IF NOT EXISTS idx_signature_documents_tenant '
    'ON signature_documents(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_event_provider '
    'ON signature_events(tenant_id, provider_id, provider_event_id)',
    'CREATE INDEX IF NOT EXISTS ix_signature_event_request '
    'ON signature_events(request_id, id)',
    'CREATE INDEX IF NOT EXISTS ix_signature_event_type '
    'ON signature_events(event_type, occurred_at)',
    'CREATE INDEX IF NOT EXISTS idx_signature_events_tenant '
    'ON signature_events(tenant_id)',
    'CREATE INDEX IF NOT EXISTS ix_signature_evidence_request '
    'ON signature_evidence_bundles(request_id, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_signature_evidence_status '
    'ON signature_evidence_bundles(status, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_signature_evidence_bundles_tenant '
    'ON signature_evidence_bundles(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_participant_role_email '
    'ON signature_participants(tenant_id, request_id, role, email)',
    'CREATE INDEX IF NOT EXISTS ix_signature_participant_order '
    'ON signature_participants(request_id, order_no)',
    'CREATE INDEX IF NOT EXISTS idx_signature_participants_tenant '
    'ON signature_participants(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_provider_code '
    'ON signature_providers(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS ix_signature_provider_active '
    'ON signature_providers(is_active)',
    'CREATE INDEX IF NOT EXISTS idx_signature_providers_tenant '
    'ON signature_providers(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_request_no '
    'ON signature_requests(tenant_id, request_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_provider_request '
    'ON signature_requests(tenant_id, provider_id, provider_request_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_idempotency '
    'ON signature_requests(tenant_id, idempotency_key)',
    'CREATE INDEX IF NOT EXISTS ix_signature_request_bo '
    'ON signature_requests(business_object_type, business_object_id)',
    'CREATE INDEX IF NOT EXISTS ix_signature_request_status '
    'ON signature_requests(status, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_signature_requests_tenant '
    'ON signature_requests(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_task '
    'ON signature_tasks(tenant_id, request_id, participant_id, document_id, action)',
    'CREATE INDEX IF NOT EXISTS ix_signature_task_seq '
    'ON signature_tasks(request_id, seq)',
    'CREATE INDEX IF NOT EXISTS ix_signature_task_status '
    'ON signature_tasks(status, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_signature_tasks_tenant '
    'ON signature_tasks(tenant_id)',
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


# --------------------------------------------------------------------- tables

def _do_tables(conn):
    for table in TABLES:
        existed = _table_exists(conn, table)
        conn.execute(TABLE_DDL[table])
        print('[v437] %s: %s' % ('SKIP' if existed else 'CREATE', table))
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    print('[v437] 索引: %d 条就绪' % len(INDEX_NAMES))


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    print('[v437] 开始: 平台级电子签署（7 表 + 26 索引）')
    _do_tables(conn)
    conn.commit()
    print('[v437] 完成: %s' % ', '.join(TABLES))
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
    """在既有连接上校验 v437（不 close）。"""
    problems = []
    for table in TABLES:
        if not _table_exists(conn, table):
            problems.append('缺少表 %s' % table)
    for index in INDEX_NAMES:
        if not _index_exists(conn, index):
            problems.append('缺少索引 %s' % index)
    if problems:
        for problem in problems:
            print('[v437] FAIL: %s' % problem)
        return False
    print('[v437] PASS: 7 表 / 26 索引齐备')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        for table in TABLES:
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
        for index in INDEX_NAMES:
            if not _index_exists(conn, index):
                problems.append('缺少索引 %s' % index)
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v437] FAIL: %s' % problem)
        return False
    print('[v437] PASS: 7 表 / 26 索引齐备')
    return True


# ------------------------------------------------------------------- downgrade

def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v437] 开始回滚: 删索引 / 7 表')
    conn = _connect(db_path)
    try:
        for index in reversed(INDEX_NAMES):
            if _index_exists(conn, index):
                conn.execute('DROP INDEX IF EXISTS %s' % index)
                print('[v437] DROP: 索引 %s' % index)
        for table in reversed(TABLES):
            if _table_exists(conn, table):
                conn.execute('DROP TABLE IF EXISTS %s' % table)
                print('[v437] DROP: 表 %s' % table)
        conn.commit()
        return True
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