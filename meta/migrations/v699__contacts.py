# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新建的 contacts 表；生产不执行 down migration。
"""[v699 2026-12-04] CRM P0 联系人表 contacts

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-02 / §4.4
      元数据: meta/schemas/contact.yaml（DDL 取自 generated_schema.sql）

范围:
  1. 新建 contacts：客商联系人档案（客户 / 供应商共用，中立对象）。
  2. (party_relation_id, party_id) 复合唯一：YAML 无复合唯一原语，此处手建。
  3. 每个 party_relation 至多一个 is_primary 由 contact_service 守卫（SQLite 无法部分唯一）。
  4. 手机 / 邮箱落在联系人本表（person_profile 回填见 v704）。

回滚:
  DROP TABLE IF EXISTS contacts（索引随表删除）。

幂等:
  全部语句 IF NOT EXISTS，可重复执行。
"""

import sqlite3
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import migrate_ddl

MIGRATION_NAME = 'v699__contacts'

TABLE_NAME = 'contacts'

CONTACT_DDL = (
    """
CREATE TABLE IF NOT EXISTS contacts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    contact_no VARCHAR(32) NOT NULL,
    party_relation_id INTEGER NOT NULL,
    party_id INTEGER,
    name VARCHAR(100) NOT NULL,
    title VARCHAR(100),
    department VARCHAR(100),
    decision_role VARCHAR(20) CHECK (decision_role IN ('economic', 'technical', 'user', 'coach')),
    is_primary INTEGER NOT NULL DEFAULT 0,
    mobile VARCHAR(32),
    email VARCHAR(200),
    owner_user_id INTEGER,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, contact_no),
    FOREIGN KEY (party_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)
""",
    'CREATE INDEX IF NOT EXISTS idx_contacts_party_relation_id ON contacts(party_relation_id)',
    'CREATE INDEX IF NOT EXISTS idx_contacts_party_id ON contacts(party_id)',
    'CREATE INDEX IF NOT EXISTS idx_contacts_org_id ON contacts(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_contacts_contact_no ON contacts(contact_no)',
    'CREATE INDEX IF NOT EXISTS idx_contacts_tenant ON contacts(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contacts_uid ON contacts(uid)',
    # 规格 §4.4：同一关系下同一 party 只允许一行联系人
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_contacts_relation_party '
    'ON contacts(tenant_id, party_relation_id, party_id)',
)


def requires_tables() -> List[str]:
    """前置表：contacts 外键引用的客商关系/主体等基础表。"""
    return ['parties', 'party_relations']


def prerequisites() -> List[str]:
    """前置迁移：无。"""
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    for statement in CONTACT_DDL:
        conn.execute(migrate_ddl(conn, statement))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v699] 开始: 联系人表 contacts')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v699] 完成: contacts + 索引')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT type FROM sqlite_master WHERE name = ?", (TABLE_NAME,)).fetchone()
        if not row or row[0] != 'table':
            print('[v699] FAIL: 缺表 %s' % TABLE_NAME)
            return False
        columns = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE_NAME)}
        required = {
            'id', 'contact_no', 'party_relation_id', 'party_id', 'name', 'title',
            'department', 'decision_role', 'is_primary', 'mobile', 'email',
            'owner_user_id', 'org_id', 'status', 'tenant_id', 'uid',
        }
        missing = required - columns
        if missing:
            print('[v699] FAIL: 缺列 %s' % ', '.join(sorted(missing)))
            return False
        indexes = {r[1] for r in conn.execute('PRAGMA index_list(%s)' % TABLE_NAME)}
        for index in ('ux_contacts_relation_party', 'idx_contacts_party_relation_id',
                      'idx_contacts_contact_no'):
            if index not in indexes:
                print('[v699] FAIL: 缺索引 %s' % index)
                return False
    finally:
        conn.close()
    print('[v699] PASS: contacts 表 + 索引就绪')
    return True


def rollback(db_path: Path) -> bool:
    print('[v699] 开始回滚: 删除 contacts')
    conn = _connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NAME)
        conn.commit()
        print('[v699] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v699] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)