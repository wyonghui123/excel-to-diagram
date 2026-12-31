# -*- coding: utf-8 -*-
"""[v430 2026-12-02] 平台级文档抽取 / OCR（2 表 + 9 索引）

依据:
  docs/specs/spec-platform-document-extraction-2026-12-02.md §4.1
  docs/specs/plan-document-extraction-impl-2026-12-02.md M0

范围:
  attachment_extractions        抽取记录（1 行 = 1 次抽取，派生数据）
  attachment_extraction_fields 字段级结果（行号 0 = 头字段，1..N = 行项目）
  9 个索引（含 partial unique 去重索引）；不动任何既有表，不新增码表。

DDL 与 meta/schemas/generated_schema.sql 逐字一致（由 sync_schema --generate 产出）。

幂等:
  CREATE TABLE/INDEX IF NOT EXISTS；重复执行安全。

回滚:
  删 9 个索引后删 2 张表；两表均为本次新建，无数据迁移。
"""

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import all_index_names, has_table

MIGRATION_NAME = 'v430__document_extraction'

EXTRACTION_TABLE = 'attachment_extractions'
FIELD_TABLE = 'attachment_extraction_fields'

# 与 meta/schemas/generated_schema.sql 逐字一致
EXTRACTION_DDL = """
CREATE TABLE IF NOT EXISTS attachment_extractions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL,
    attachment_sha256 VARCHAR(64) NOT NULL,
    doc_type VARCHAR(40) NOT NULL DEFAULT 'vendor_invoice',
    engine VARCHAR(40) NOT NULL,
    engine_version VARCHAR(80) NOT NULL,
    channel VARCHAR(20) NOT NULL,
    doc_subtype VARCHAR(40),
    jurisdiction VARCHAR(20) NOT NULL DEFAULT 'CN',
    document_standard VARCHAR(40),
    invoice_identity VARCHAR(80),
    status VARCHAR(20) NOT NULL DEFAULT 'queued',
    disposition VARCHAR(20) NOT NULL DEFAULT 'pending',
    disposition_reason VARCHAR(60),
    buyer_org_id INTEGER,
    verify_status VARCHAR(20) NOT NULL DEFAULT 'unverified',
    verify_result_json TEXT,
    verified_at DATETIME,
    verify_channel VARCHAR(20),
    deduction_status VARCHAR(20) NOT NULL DEFAULT 'none',
    used_by_type VARCHAR(40),
    used_by_id INTEGER,
    page_count INTEGER,
    confidence_avg REAL,
    warnings_json TEXT,
    raw_json TEXT,
    error_code VARCHAR(60),
    error_msg TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER,
    draft_target_type VARCHAR(40),
    draft_target_id INTEGER,
    draft_created_at DATETIME,
    requested_by VARCHAR(200),
    started_at DATETIME,
    finished_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

FIELD_DDL = """
CREATE TABLE IF NOT EXISTS attachment_extraction_fields (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id INTEGER NOT NULL,
    field_key VARCHAR(80) NOT NULL,
    line_no INTEGER NOT NULL DEFAULT 0,
    field_value TEXT,
    value_type VARCHAR(20),
    confidence REAL,
    is_inferred INTEGER NOT NULL DEFAULT 0,
    is_ambiguous INTEGER NOT NULL DEFAULT 0,
    page_no INTEGER,
    bbox_x REAL,
    bbox_y REAL,
    bbox_w REAL,
    bbox_h REAL,
    corrected_by VARCHAR(200),
    corrected_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_dedup '
    'ON attachment_extractions(tenant_id, attachment_sha256, doc_type, '
    "engine, engine_version) WHERE status IN ('queued','running','succeeded')",
    'CREATE INDEX IF NOT EXISTS ix_extraction_attachment '
    'ON attachment_extractions(attachment_id, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_extraction_queue '
    'ON attachment_extractions(status, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_extraction_identity '
    'ON attachment_extractions(invoice_identity)',
    'CREATE INDEX IF NOT EXISTS ix_extraction_disposition '
    'ON attachment_extractions(disposition, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_attachment_extractions_tenant '
    'ON attachment_extractions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_field '
    'ON attachment_extraction_fields(tenant_id, extraction_id, field_key, line_no)',
    'CREATE INDEX IF NOT EXISTS ix_extraction_field_key '
    'ON attachment_extraction_fields(field_key)',
    'CREATE INDEX IF NOT EXISTS idx_attachment_extraction_fields_tenant '
    'ON attachment_extraction_fields(tenant_id)',
)

INDEX_NAMES = (
    'uq_extraction_dedup',
    'ix_extraction_attachment',
    'ix_extraction_queue',
    'ix_extraction_identity',
    'ix_extraction_disposition',
    'idx_attachment_extractions_tenant',
    'uq_extraction_field',
    'ix_extraction_field_key',
    'idx_attachment_extraction_fields_tenant',
)


# --------------------------------------------------------------------- helpers

def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    return has_table(conn, table)


def _index_exists(conn, index):
    return index in all_index_names(conn)


def _ddl(conn, ddl):
    if getattr(conn, 'is_pg_shim', False):
        return ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    return ddl


# --------------------------------------------------------------------- tables

def _do_tables(conn):
    for table, ddl in ((EXTRACTION_TABLE, EXTRACTION_DDL),
                       (FIELD_TABLE, FIELD_DDL)):
        existed = _table_exists(conn, table)
        conn.execute(_ddl(conn, ddl))
        print('[v430] %s: %s' % ('SKIP' if existed else 'CREATE', table))
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    print('[v430] 索引: %d 条就绪' % len(INDEX_NAMES))


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    """连接级迁移：不 commit / 不关闭连接（由调用方管理事务）。"""
    _do_tables(conn)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v430] 开始: 平台级文档抽取（2 表 + 9 索引）')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v430] 完成: attachment_extractions / '
              'attachment_extraction_fields')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------------- verify

def verify_conn(conn) -> bool:
    problems = []
    for table in (EXTRACTION_TABLE, FIELD_TABLE):
        if not _table_exists(conn, table):
            problems.append('缺少表 %s' % table)
    existing_indexes = set(all_index_names(conn))
    for index in INDEX_NAMES:
        if index not in existing_indexes:
            problems.append('缺少索引 %s' % index)
    if problems:
        for problem in problems:
            print('[v430] FAIL: %s' % problem)
        return False
    print('[v430] PASS: 2 表 / 9 索引齐备')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


# ------------------------------------------------------------------- downgrade

def rollback_conn(conn) -> bool:
    """连接级回滚：不 commit / 不关闭连接（由调用方管理事务）。"""
    for index in INDEX_NAMES:
        if _index_exists(conn, index):
            conn.execute('DROP INDEX IF EXISTS %s' % index)
            print('[v430] DROP: 索引 %s' % index)
    for table in (FIELD_TABLE, EXTRACTION_TABLE):
        if _table_exists(conn, table):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
            print('[v430] DROP: 表 %s' % table)
    return True


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v430] 开始回滚: 删索引 / 2 表')
    conn = _connect(db_path)
    try:
        rollback_conn(conn)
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