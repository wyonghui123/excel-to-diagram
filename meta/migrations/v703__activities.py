# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新建的 activities 表；生产不执行 down migration。
"""[v703 2026-12-04] CRM P0 活动表 activities

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-06 / §4.4 / §5.9
      元数据: meta/schemas/activity.yaml（DDL 取自 generated_schema.sql）

范围:
  1. 新建 activities：拜访 / 电话 / 邮件 / 会议 / 微信等活动事实。
  2. 无删除权限：取消走 status=cancelled，保留事实（authorization 无 delete）。
  3. 5 个关联（lead/opportunity/contact/account/case）至少一个非空、
     planned 必填 scheduled_at、completed 必填 occurred_at、cancel 必填原因，
     均由 activity_service 守卫。
  4. 取号序列 ACTIVITY_NO 已在 v698 种入。

回滚:
  DROP TABLE IF EXISTS activities。

幂等:
  全部语句 IF NOT EXISTS，可重复执行。
"""

import sqlite3
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import migrate_ddl

MIGRATION_NAME = 'v703__activities'

TABLE_NAME = 'activities'

ACTIVITY_DDL = (
    """
CREATE TABLE IF NOT EXISTS activities (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    activity_no VARCHAR(32) NOT NULL,
    activity_type VARCHAR(20) NOT NULL,
    subject VARCHAR(200) NOT NULL,
    content TEXT,
    scheduled_at DATETIME,
    occurred_at DATETIME,
    duration_min INTEGER,
    direction VARCHAR(20),
    result VARCHAR(200),
    next_step TEXT,
    lead_id INTEGER,
    opportunity_id INTEGER,
    contact_id INTEGER,
    account_id INTEGER,
    case_id INTEGER,
    owner_user_id INTEGER,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'planned',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, activity_no),
    FOREIGN KEY (lead_id) REFERENCES crm_leads(id),
    FOREIGN KEY (opportunity_id) REFERENCES crm_opportunities(id),
    FOREIGN KEY (contact_id) REFERENCES contacts(id),
    FOREIGN KEY (account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (case_id) REFERENCES cases(id),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)
""",
    'CREATE INDEX IF NOT EXISTS idx_activities_contact_id ON activities(contact_id)',
    'CREATE INDEX IF NOT EXISTS idx_activities_case_id ON activities(case_id)',
    'CREATE INDEX IF NOT EXISTS idx_activities_org_id ON activities(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_activities_activity_no ON activities(activity_no)',
    'CREATE INDEX IF NOT EXISTS idx_activities_tenant ON activities(tenant_id)',
    # 线索 / 商机时间线、客户时间线、我的待办高频过滤
    'CREATE INDEX IF NOT EXISTS idx_activities_lead_id ON activities(lead_id)',
    'CREATE INDEX IF NOT EXISTS idx_activities_opportunity_id ON activities(opportunity_id)',
    'CREATE INDEX IF NOT EXISTS idx_activities_account_id ON activities(account_id)',
    'CREATE INDEX IF NOT EXISTS idx_activities_owner ON activities(owner_user_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_activities_scheduled ON activities(tenant_id, status, scheduled_at)',
)


def requires_tables() -> List[str]:
    """前置表：activities 外键引用的线索/商机/联系人/客户/组织等。"""
    return ['crm_leads', 'crm_opportunities', 'contacts',
            'customer_accounts', 'employees', 'orgs']


def prerequisites() -> List[str]:
    """前置迁移：v700/v701/v699（线索/商机/联系人）。"""
    return ['v699__contacts', 'v700__crm_leads', 'v701__crm_opportunities']


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    for statement in ACTIVITY_DDL:
        conn.execute(migrate_ddl(conn, statement))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v703] 开始: 活动表 activities')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v703] 完成: activities + 索引')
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
            print('[v703] FAIL: 缺表 %s' % TABLE_NAME)
            return False
        columns = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE_NAME)}
        required = {
            'id', 'activity_no', 'activity_type', 'subject', 'content',
            'scheduled_at', 'occurred_at', 'duration_min', 'direction', 'result',
            'next_step', 'lead_id', 'opportunity_id', 'contact_id', 'account_id',
            'case_id', 'owner_user_id', 'org_id', 'status', 'tenant_id',
        }
        missing = required - columns
        if missing:
            print('[v703] FAIL: 缺列 %s' % ', '.join(sorted(missing)))
            return False
        indexes = {r[1] for r in conn.execute('PRAGMA index_list(%s)' % TABLE_NAME)}
        for index in ('idx_activities_activity_no', 'idx_activities_lead_id',
                      'idx_activities_opportunity_id', 'idx_activities_account_id'):
            if index not in indexes:
                print('[v703] FAIL: 缺索引 %s' % index)
                return False
    finally:
        conn.close()
    print('[v703] PASS: activities 表 + 索引就绪')
    return True


def rollback(db_path: Path) -> bool:
    print('[v703] 开始回滚: 删除 activities')
    conn = _connect(db_path)
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NAME)
        conn.commit()
        print('[v703] 回滚完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v703] 回滚失败: %s' % exc)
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