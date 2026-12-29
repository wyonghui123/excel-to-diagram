# -*- coding: utf-8 -*-
"""[v712 2026-12-05] 供应商地点 P2-04：存量回填

依据: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md §4.6 FR-P2-04

范围:
  将 vendor_accounts.default_outsourcing_location_id（唯一默认 site 真源）
  回填为 vendor_sites 绑定行：
    · 仅当 location 存在且 location_type='supplier_site'；
    · location.party_id 为空或等于关系对手 party2_id；
    · 幂等：NOT EXISTS (party_relation_id, location_id) 防重复；
    · valid_from = 当天，status='active'。
  回填后 default_outsourcing_location_id 保持不动（仍为默认 site 唯一真源）。

回滚:
  不删除已回填的绑定行（无法区分人工维护与回填；删除会丢业务数据）。
"""
import sqlite3
from datetime import datetime
from pathlib import Path

from meta.migrations._migration_schema import has_table, table_columns

MIGRATION_NAME = 'v712__vendor_site_backfill'


def requires_tables():
    return ['vendor_accounts', 'vendor_sites', 'locations', 'party_relations']


def prerequisites():
    return []


def _backfill_conn(conn) -> int:
    for table in ('vendor_accounts', 'vendor_sites', 'locations',
                  'party_relations'):
        if not has_table(conn, table):
            print('  - [SKIP] %s 不存在' % table)
            return 0
    if 'default_outsourcing_location_id' not in set(
            table_columns(conn, 'vendor_accounts')):
        print('  - [SKIP] vendor_accounts.default_outsourcing_location_id 不存在')
        return 0

    now = datetime.now()
    today = '%04d-%02d-%02d' % (now.year, now.month, now.day)
    stamp = '%s %02d:%02d:%02d' % (
        today, now.hour, now.minute, now.second)
    cursor = conn.execute(
        """
        INSERT INTO vendor_sites
            (party_relation_id, location_id, valid_from, status,
             tenant_id, created_at)
        SELECT va.relation_id,
               va.default_outsourcing_location_id,
               ?,
               'active',
               COALESCE(va.tenant_id, 1),
               ?
          FROM vendor_accounts va
          JOIN party_relations pr ON pr.id = va.relation_id
          JOIN locations loc ON loc.id = va.default_outsourcing_location_id
         WHERE va.default_outsourcing_location_id IS NOT NULL
           AND loc.location_type = 'supplier_site'
           AND (loc.party_id IS NULL OR loc.party_id = pr.party2_id)
           AND NOT EXISTS (
               SELECT 1 FROM vendor_sites vs
                WHERE vs.party_relation_id = va.relation_id
                  AND vs.location_id = va.default_outsourcing_location_id)
        """, (today, stamp))
    return cursor.rowcount or 0


def migrate_conn(conn):
    created = _backfill_conn(conn)
    print('  - [BACKFILL] 新增绑定 %d 条' % created)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v712] 开始: 回填供应商默认地点到 vendor_sites')
    conn = sqlite3.connect(str(db_path))
    try:
        migrate_conn(conn)
        conn.commit()
    finally:
        conn.close()
    print('[v712] 完成')
    return True


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify(db_path: Path) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        required = ('vendor_accounts', 'vendor_sites')
        if not all(has_table(conn, t) for t in required):
            return True
        if 'default_outsourcing_location_id' not in set(
                table_columns(conn, 'vendor_accounts')):
            return True
        if not has_table(conn, 'locations') or not has_table(conn, 'party_relations'):
            return True
        pending = conn.execute(
            """
            SELECT COUNT(*)
              FROM vendor_accounts va
              JOIN party_relations pr ON pr.id = va.relation_id
              JOIN locations loc ON loc.id = va.default_outsourcing_location_id
              LEFT JOIN vendor_sites vs
                ON vs.party_relation_id = va.relation_id
               AND vs.location_id = va.default_outsourcing_location_id
             WHERE va.default_outsourcing_location_id IS NOT NULL
               AND loc.location_type = 'supplier_site'
               AND (loc.party_id IS NULL OR loc.party_id = pr.party2_id)
               AND vs.id IS NULL
            """).fetchone()[0]
        if pending:
            print('[v712] 校验失败：仍有 %d 条默认地点未回填' % pending)
            return False
        return True
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    print('[v712] 回滚: 保留已回填绑定（无法区分人工维护，需人工处理）')
    return True
