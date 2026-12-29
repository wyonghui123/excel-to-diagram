# -*- coding: utf-8 -*-
"""[v715 2026-12-29] 自然人联系方式回填：person_profiles → person_contacts（SASS B2 / D-SS-2）

依据: docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md §4-B2
      meta/schemas/person_contact.yaml（自然人联系方式唯一真源）

范围:
  1. 把 person_profiles.mobile / email 中非空的旧列值回填到 person_contacts；
  2. 该自然人已存在同 contact_type 记录时跳过（按 person_id + contact_type 判重）；
  3. 回填行 is_primary=1、is_verified=0、effective_start_date=COALESCE(created_at, 当天)；
  4. 幂等：NOT EXISTS 过滤，重复执行不新增行、不覆盖人工维护记录。

回滚:
  不删除回填行（无法与人工维护记录区分）。仅保留 verify 校验，不 DROP 旧列。
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table

MIGRATION_NAME = 'v715__person_contact_backfill'

_BACKFILL_SQL = """
INSERT INTO person_contacts
    (person_id, contact_type, value, is_primary, is_verified,
     effective_start_date, tenant_id)
SELECT pp.party_id, ?, TRIM(pp.{column}), 1, 0,
       COALESCE(pp.created_at, CURRENT_DATE), COALESCE(pp.tenant_id, 1)
  FROM person_profiles pp
 WHERE COALESCE(TRIM(pp.{column}), '') <> ''
   AND NOT EXISTS (
       SELECT 1 FROM person_contacts pc
        WHERE pc.person_id = pp.party_id
          AND pc.contact_type = ?)
"""

_LEGACY_COLUMNS = (('mobile', 'mobile'), ('email', 'email'))


def requires_tables():
    return ['person_profiles', 'person_contacts']


def prerequisites():
    return []


def _backfill_conn(conn):
    if not all(has_table(conn, table) for table in requires_tables()):
        return 0
    inserted = 0
    for column, contact_type in _LEGACY_COLUMNS:
        sql = _BACKFILL_SQL.format(column=column)
        cursor = conn.execute(sql, (contact_type, contact_type))
        inserted += cursor.rowcount or 0
    return inserted


def migrate_conn(conn):
    """在已打开连接上执行回填（调用方控制事务）。"""
    inserted = _backfill_conn(conn)
    print('[v715] 回填 person_contacts %d 条' % inserted)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v715] 开始: 回填 person_profiles.mobile/email → person_contacts')
    conn = sqlite3.connect(str(db_path))
    try:
        migrate_conn(conn)
        conn.commit()
    finally:
        conn.close()
    print('[v715] 完成')
    return True


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify(db_path: Path) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        if not all(has_table(conn, table) for table in requires_tables()):
            return True
        pending = 0
        for column, contact_type in _LEGACY_COLUMNS:
            sql = """
                SELECT COUNT(*)
                  FROM person_profiles pp
                 WHERE COALESCE(TRIM(pp.{column}), '') <> ''
                   AND NOT EXISTS (
                       SELECT 1 FROM person_contacts pc
                        WHERE pc.person_id = pp.party_id
                          AND pc.contact_type = ?)
            """.format(column=column)
            pending += conn.execute(sql, (contact_type,)).fetchone()[0]
        if pending:
            print('[v715] 校验失败：仍有 %d 条联系方式未回填' % pending)
            return False
        print('[v715] 校验通过')
        return True
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    print('[v715] 回滚: 保留已回填的 person_contacts（无法区分人工维护记录）')
    return True


downgrade = rollback
