# -*- coding: utf-8 -*-
"""[v704 2026-12-04] 联系人信息回填：person_profiles → contacts

依据: docs/specs/spec-crm-platform-2026-12-04.md §14.3 P0-08
      元数据: meta/schemas/contact.yaml / person_profile.yaml

范围:
  1. 把 person_profiles 中非空的 mobile / email 回填到中立联系人档案 contacts；
  2. 联系人归属关系（party_relation_id）取该自然人所在的第一条 active 关系；
     无 active 关系的历史人员跳过（不可为空，也无法凭空建关系）；
  3. contact_no 使用 `CON-MIG-{person_profile.id:06d}`，与取号序列
     `CON-{DATE:yyyymmdd}-{SEQ:4}` 不重叠，后续取号不会撞号；
  4. is_primary 一律 0：同一关系的主联系人唯一性由 contact_service 守卫，
     迁移不猜测业务主联系人；
  5. 幂等：按 (tenant_id, party_relation_id, party_id) 已存在即跳过；
     重复执行不会新增行，也不会覆盖人工维护后的联系人。

回滚:
  仅删除本次回填生成的 `CON-MIG-%` 行；不触碰人工新建的联系人。
"""

import sqlite3
from pathlib import Path
from typing import List

MIGRATION_NAME = 'v704__contact_info_backfill'

MIGRATION_PREFIX = 'CON-MIG-'

_SELECT_SOURCE = """
SELECT pp.id AS profile_id,
       pp.party_id AS party_id,
       pp.mobile AS mobile,
       pp.email AS email,
       COALESCE(pp.tenant_id, 1) AS tenant_id,
       p.name AS party_name
  FROM person_profiles pp
  JOIN parties p ON p.id = pp.party_id
 WHERE COALESCE(pp.mobile, '') <> ''
    OR COALESCE(pp.email, '') <> ''
"""

_SELECT_RELATION = """
SELECT id FROM party_relations
 WHERE status = 'active'
   AND (party2_id = ? OR party1_id = ?)
 ORDER BY CASE WHEN party2_id = ? THEN 0 ELSE 1 END, id
 LIMIT 1
"""


def requires_tables() -> List[str]:
    """前置表：person_profiles / parties / party_relations / contacts。"""
    return ['person_profiles', 'parties', 'party_relations', 'contacts']


def prerequisites() -> List[str]:
    """前置迁移：v699（contacts 表）。"""
    return ['v699__contacts']


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    inserted = 0
    skipped_no_relation = 0
    skipped_exists = 0
    rows = conn.execute(_SELECT_SOURCE).fetchall()
    for (profile_id, party_id, mobile, email, tenant_id, party_name) in rows:
        relation = conn.execute(
            _SELECT_RELATION, (party_id, party_id, party_id)).fetchone()
        if not relation:
            # 无客商关系可归属：原值保留在 person_profiles，不落 contacts
            skipped_no_relation += 1
            continue
        relation_id = relation[0]
        exists = conn.execute(
            "SELECT 1 FROM contacts "
            "WHERE tenant_id = ? AND party_relation_id = ? AND party_id = ?",
            (tenant_id, relation_id, party_id)).fetchone()
        if exists:
            skipped_exists += 1
            continue
        conn.execute(
            "INSERT INTO contacts (contact_no, party_relation_id, party_id, "
            "name, mobile, email, is_primary, status, tenant_id) "
            "VALUES (?, ?, ?, ?, ?, ?, 0, 'active', ?)",
            ('%s%06d' % (MIGRATION_PREFIX, profile_id), relation_id,
             party_id, party_name, mobile, email, tenant_id))
        inserted += 1
    print('[v704] 完成: 新增联系人 %d 条（来源 %d 条人员档案；'
          '无关系跳过 %d 条，已存在跳过 %d 条）'
          % (inserted, len(rows), skipped_no_relation, skipped_exists))
    return {'inserted': inserted, 'skipped_no_relation': skipped_no_relation,
            'skipped_exists': skipped_exists}


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v704] 开始: 回填 person_profiles → contacts')
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


def verify_conn(conn) -> bool:
    backfilled = conn.execute(
        "SELECT COUNT(*) FROM contacts WHERE contact_no LIKE ?",
        (MIGRATION_PREFIX + '%',)).fetchone()[0]
    # 所有有联系方式且有可用关系的档案都必须已有联系人
    missing = conn.execute(
        "SELECT COUNT(*) FROM person_profiles pp "
        " JOIN parties p ON p.id = pp.party_id "
        " WHERE (COALESCE(pp.mobile, '') <> '' OR COALESCE(pp.email, '') <> '') "
        "   AND EXISTS (SELECT 1 FROM party_relations pr "
        "                WHERE pr.status = 'active' "
        "                  AND (pr.party2_id = pp.party_id "
        "                       OR pr.party1_id = pp.party_id)) "
        "   AND NOT EXISTS (SELECT 1 FROM contacts c "
        "                    WHERE c.party_id = pp.party_id)").fetchone()[0]
    if missing:
        print('[v704] FAIL: %d 条人员档案未回填联系人' % missing)
        return False
    print('[v704] PASS: 回填联系人 %d 条，无遗漏' % backfilled)
    return True


def verify(db_path: Path) -> bool:
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v704] 开始回滚: 删除回填联系人')
    cursor = conn.execute(
        "DELETE FROM contacts WHERE contact_no LIKE ?",
        (MIGRATION_PREFIX + '%',))
    conn.commit()
    print('[v704] 回滚完成: 删除 %d 条' % cursor.rowcount)
    return True


def rollback(db_path: Path) -> bool:
    print('[v704] 开始回滚: 删除回填联系人')
    conn = _connect(db_path)
    try:
        return rollback_conn(conn)
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v704] 回滚失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta.db')
    migrate(target)
    verify(target)