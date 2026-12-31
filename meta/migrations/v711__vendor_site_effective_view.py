# [ALLOW_DESTRUCTIVE] rollback 仅删除本迁移创建的有效状态只读视图
# -*- coding: utf-8 -*-
"""[v711 2026-12-05] 供应商地点 P2-04：有效状态视图

依据: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md §4.6 FR-P2-04

范围:
  1. 创建只读视图 ``v_vendor_site_effective``：在 vendor_sites 全列基础上
     追加读时派生列 ``effective_status``：
       status='inactive'                         → inactive
       valid_from > today                        → scheduled
       valid_to IS NOT NULL AND valid_to < today → expired
       其余                                       → active
  2. 派生不落库、不使用 computed（平台仅支持聚合类计算），
     服务端 ``VendorSiteService.effective_status`` 与视图口径保持一致。

回滚:
  DROP VIEW IF EXISTS v_vendor_site_effective
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table, has_view

MIGRATION_NAME = 'v711__vendor_site_effective_view'

VIEW_NAME = 'v_vendor_site_effective'

_VIEW_SQL_TEMPLATE = """
CREATE VIEW IF NOT EXISTS v_vendor_site_effective AS
SELECT
    vs.*,
    CASE
        WHEN vs.status = 'inactive' THEN 'inactive'
        WHEN substr(vs.valid_from, 1, 10) > {today} THEN 'scheduled'
        WHEN vs.valid_to IS NOT NULL
             AND substr(vs.valid_to, 1, 10) < {today} THEN 'expired'
        ELSE 'active'
    END AS effective_status
FROM vendor_sites vs
"""

VIEW_SQL = _VIEW_SQL_TEMPLATE.format(today="date('now', 'localtime')")


def requires_tables():
    return ['vendor_sites']


def prerequisites():
    return []


def migrate_conn(conn):
    if not has_table(conn, 'vendor_sites'):
        print('  - [SKIP] vendor_sites 不存在（由 schema 初始化创建）')
        return True
    conn.execute(VIEW_SQL)
    print('  - [CREATE] 视图 %s' % VIEW_NAME)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v711] 开始: 创建供应商地点有效状态视图')
    conn = sqlite3.connect(str(db_path))
    try:
        migrate_conn(conn)
        conn.commit()
    finally:
        conn.close()
    print('[v711] 完成')
    return True


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify_conn(conn) -> bool:
    if not has_table(conn, 'vendor_sites'):
        return True
    if not has_view(conn, VIEW_NAME):
        print('[v711] 校验失败：缺少视图 %s' % VIEW_NAME)
        return False
    return True


def verify(db_path: Path) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    return True


def rollback(db_path: Path) -> bool:
    print('[v711] 回滚: 删除视图 %s' % VIEW_NAME)
    conn = sqlite3.connect(str(db_path))
    try:
        rollback_conn(conn)
        conn.commit()
    finally:
        conn.close()
    return True
