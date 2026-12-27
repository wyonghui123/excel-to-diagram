# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新建的 crm_leads 表；生产不执行 down migration。
"""[v700 2026-12-04] CRM P0 销售线索表 crm_leads

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-03 / §4.4 / §5.2
      元数据: meta/schemas/crm_lead.yaml（DDL 取自 generated_schema.sql）

范围:
  1. 新建 crm_leads；status 状态机由 YAML transitions 驱动。
  2. 转化字段 converted_account_id / converted_contact_id / converted_opportunity_id
     由 crm_lead_service 在事务内写入，状态机 convert 守卫。
  3. 取号序列 CRM_LEAD_NO 已在 v698 种入。

回滚:
  DROP TABLE IF EXISTS crm_leads。

幂等:
  全部语句 IF NOT EXISTS，可重复执行。
"""

import sqlite3
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import migrate_ddl

MIGRATION_NAME = 'v700__crm_leads'

TABLE_NAME = 'crm_leads'

LEAD_DDL = (
    """
CREATE TABLE IF NOT EXISTS crm_leads (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    lead_no VARCHAR(32) NOT NULL,
    name VARCHAR(200) NOT NULL,
    contact_name VARCHAR(100),
    mobile VARCHAR(32),
    email VARCHAR(200),
    source VARCHAR(20) NOT NULL CHECK (source IN ('web', 'phone', 'referral', 'exhibition', 'partner', 'advertisement', 'other')),
    industry VARCHAR(100),
    region VARCHAR(100),
    estimated_amount REAL,
    currency_id INTEGER,
    owner_user_id INTEGER,
    pool_status VARCHAR(20) NOT NULL DEFAULT 'private' CHECK (pool_status IN ('private', 'public')),
    next_follow_at DATETIME,
    last_activity_at DATETIME,
    converted_account_id INTEGER,
    converted_contact_id INTEGER,
    converted_opportunity_id INTEGER,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'new',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, lead_no),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (converted_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (converted_contact_id) REFERENCES contacts(id),
    FOREIGN KEY (converted_opportunity_id) REFERENCES crm_opportunities(id)
)
""",
    'CREATE INDEX IF NOT EXISTS idx_crm_leads_org_id ON crm_leads(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_crm_leads_lead_no ON crm_leads(lead_no)',
    'CREATE INDEX IF NOT EXISTS idx_crm_leads_tenant ON crm_leads(tenant_id)',
    # 线索池 / 我的线索高频过滤
    'CREATE INDEX IF NOT EXISTS idx_crm_leads_status ON crm_leads(tenant_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_crm_leads_owner ON crm_leads(owner_user_id)',
)


def requires_tables() -> List[str]:
    """前置表：crm_leads 外键引用的客商/组织等基础表。"""
    return ['customer_accounts', 'employees', 'orgs']


def prerequisites() -> List[str]:
    """前置迁移：无（v701 商机表 FK 为逻辑前向引用）。"""
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    for statement in LEAD_DDL:
        conn.execute(migrate_ddl(conn, statement))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v700] 开始: 销售线索表 crm_leads')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v700] 完成: crm_leads + 索引')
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
            print('[v700] FAIL: 缺表 %s' % TABLE_NAME)
            return False
        columns = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE_NAME)}
        required = {
            'id', 'lead_no', 'name', 'contact_name', 'mobile', 'email', 'source',
            'industry', 'region', 'estimated_amount', 'currency_id', 'owner_user_id',
            'pool_status', 'next_follow_at', 'last_activity_at',
            'converted_account_id', 'converted_contact_id',
            'converted_opportunity_id', 'org_id', 'status', 'tenant_id',
        }
        missing = required - columns
        if missing:
            print('[v700] FAIL: 缺列 %s' % ', '.join(sorted(missing)))
            return False
        indexes = {r[1] for r in conn.execute('PRAGMA index_list(%s)' % TABLE_NAME)}
        for index in ('idx_crm_leads_lead_no', 'idx_crm_leads_status'):
            if index not in indexes:
                print('[v700] FAIL: 缺索引 %s' % index)
                return False
    finally:
        conn.close()
    print('[v700] PASS: crm_leads 表 + 索引就绪')
    return True


def rollback(db_path: Path) -> bool:
    print('[v700] 开始回滚: 删除 crm_leads')
    conn = _connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NAME)
        conn.commit()
        print('[v700] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v700] 回滚失败: %s' % exc)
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