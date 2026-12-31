# -*- coding: utf-8 -*-
"""[v351 2026-11-22] MDM-P1 FR-7：跨实例身份别名表

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec-master-data-governance-2026-11-22.md §14
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md §3.1

内容:
  ``collab_identity_alias``：外部身份 / 合并别名到本地 uid 的单跳解析表。
  DDL 与 ``meta/schemas/collab_identity_alias.yaml`` 同构，由
  ``sync_schema --check --against snapshot`` 兜底防漂移。

幂等: CREATE TABLE/INDEX IF NOT EXISTS。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v351__collab_identity_alias'

TABLE = 'collab_identity_alias'

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS collab_identity_alias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_type VARCHAR(20) NOT NULL
        CHECK (alias_type IN ('uid_alias', 'external_ref')),
    scope VARCHAR(64) NOT NULL DEFAULT 'local',
    alias_value VARCHAR(200) NOT NULL,
    alias_normalized VARCHAR(200) NOT NULL,
    uid VARCHAR(40),
    object_type VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    reason VARCHAR(200),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

INDEXES = (
    ('uq_identity_alias',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_identity_alias '
     'ON collab_identity_alias(tenant_id, alias_type, scope, alias_normalized)'),
    ('idx_identity_alias_uid',
     'CREATE INDEX IF NOT EXISTS idx_identity_alias_uid '
     'ON collab_identity_alias(uid)'),
    ('idx_identity_alias_uid_status',
     'CREATE INDEX IF NOT EXISTS idx_identity_alias_uid_status '
     'ON collab_identity_alias(uid, alias_type, status)'),
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _index_names(conn: sqlite3.Connection) -> set:
    from meta.migrations._migration_schema import all_index_names
    return set(all_index_names(conn))


def migrate_conn(conn) -> bool:
    ddl = TABLE_DDL
    if getattr(conn, 'is_pg_shim', False):
        ddl = ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    conn.execute(ddl)
    for _name, idx_ddl in INDEXES:
        conn.execute(idx_ddl)
    return True


def migrate(db_path, skip_backup=True) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    path = Path(db_path)
    if not path.exists():
        print('[v351] SKIP: database not found: %s' % path)
        return True

    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.execute('BEGIN')
        migrate_conn(conn)
        conn.commit()
        print('[v351] 完成：%s 与 3 个索引就绪' % TABLE)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 部分历史迁移以 `upgrade()` 命名；保留别名便于手工调用。
upgrade = migrate


def verify_conn(conn) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v351 verify] FAIL: 缺表 %s' % TABLE)
        return False
    existing = _index_names(conn)
    missing = [name for name, _ddl in INDEXES if name not in existing]
    if missing:
        print('[v351 verify] FAIL: 缺索引 %s' % ', '.join(missing))
        return False
    print('[v351 verify] OK')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v351 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()
