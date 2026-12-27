# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新建的 crm_opportunities 表；生产不执行 down migration。
"""[v701 2026-12-04] CRM P0 商机表 crm_opportunities

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-04 / §4.4 / §5.3
      元数据: meta/schemas/crm_opportunity.yaml（DDL 取自 generated_schema.sql）

范围:
  1. 新建 crm_opportunities；status 状态机由 YAML transitions 驱动。
  2. stage 是普通字段（5 段），单步前进/回退与 won/lost 只读由
     crm_opportunity_service 守卫。
  3. amount 为行金额汇总（computed），由服务层重算，不接受直写。
  4. 取号序列 CRM_OPP_NO 已在 v698 种入。

回滚:
  DROP TABLE IF EXISTS crm_opportunities。

幂等:
  全部语句 IF NOT EXISTS，可重复执行。
"""

import sqlite3
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import migrate_ddl

MIGRATION_NAME = 'v701__crm_opportunities'

TABLE_NAME = 'crm_opportunities'

OPPORTUNITY_DDL = (
    """
CREATE TABLE IF NOT EXISTS crm_opportunities (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    opp_no VARCHAR(32) NOT NULL,
    name VARCHAR(200) NOT NULL,
    account_id INTEGER NOT NULL,
    primary_contact_id INTEGER,
    stage VARCHAR(20) NOT NULL DEFAULT 'qualify',
    amount REAL,
    currency_id INTEGER,
    probability INTEGER,
    expected_close_date DATETIME,
    actual_close_date DATETIME,
    source_lead_id INTEGER,
    owner_user_id INTEGER NOT NULL,
    org_id INTEGER,
    sales_org_id INTEGER,
    salesperson_id INTEGER,
    competitor VARCHAR(200),
    win_reason TEXT,
    loss_reason TEXT,
    forecast_category VARCHAR(20) CHECK (forecast_category IN ('pipeline', 'best_case', 'commit', 'omitted')),
    close_reason TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'open',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, opp_no),
    FOREIGN KEY (account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (primary_contact_id) REFERENCES contacts(id),
    FOREIGN KEY (source_lead_id) REFERENCES crm_leads(id),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id)
)
""",
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_org_id ON crm_opportunities(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_salesperson_id ON crm_opportunities(salesperson_id)',
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_opp_no ON crm_opportunities(opp_no)',
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_tenant ON crm_opportunities(tenant_id)',
    # 商机漏斗 / 我的商机高频过滤
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_account ON crm_opportunities(account_id)',
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_status ON crm_opportunities(tenant_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_crm_opportunities_owner ON crm_opportunities(owner_user_id)',
)


def requires_tables() -> List[str]:
    """前置表：crm_opportunities 外键引用的客户/组织/人员等基础表。"""
    return ['customer_accounts', 'employees', 'orgs', 'salespersons']


def prerequisites() -> List[str]:
    """前置迁移：无（source_lead_id / primary_contact_id 为前向逻辑引用）。"""
    return []


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    for statement in OPPORTUNITY_DDL:
        conn.execute(migrate_ddl(conn, statement))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v701] 开始: 商机表 crm_opportunities')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v701] 完成: crm_opportunities + 索引')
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
            print('[v701] FAIL: 缺表 %s' % TABLE_NAME)
            return False
        columns = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE_NAME)}
        required = {
            'id', 'opp_no', 'name', 'account_id', 'primary_contact_id', 'stage',
            'amount', 'currency_id', 'probability', 'expected_close_date',
            'actual_close_date', 'source_lead_id', 'owner_user_id', 'org_id',
            'sales_org_id', 'salesperson_id', 'competitor', 'win_reason',
            'loss_reason', 'forecast_category', 'close_reason', 'status',
            'tenant_id',
        }
        missing = required - columns
        if missing:
            print('[v701] FAIL: 缺列 %s' % ', '.join(sorted(missing)))
            return False
        indexes = {r[1] for r in conn.execute('PRAGMA index_list(%s)' % TABLE_NAME)}
        for index in ('idx_crm_opportunities_opp_no', 'idx_crm_opportunities_account'):
            if index not in indexes:
                print('[v701] FAIL: 缺索引 %s' % index)
                return False
    finally:
        conn.close()
    print('[v701] PASS: crm_opportunities 表 + 索引就绪')
    return True


def rollback(db_path: Path) -> bool:
    print('[v701] 开始回滚: 删除 crm_opportunities')
    conn = _connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NAME)
        conn.commit()
        print('[v701] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v701] 回滚失败: %s' % exc)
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