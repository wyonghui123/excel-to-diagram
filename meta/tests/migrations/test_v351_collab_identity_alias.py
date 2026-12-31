# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 仅在非 PG 分支用 sqlite_master 校验唯一索引 SQL 含 tenant_id
"""v351 ``collab_identity_alias`` 迁移断言（MDM-P1 FR-7）。

验证：幂等 migrate/verify、列集合、唯一索引含 tenant_id。
不需要种子 DML。
"""
from meta.migrations import v351__collab_identity_alias as v351
from meta.migrations._migration_schema import all_index_names, has_table, table_columns
from meta.tests.test_db_support import new_compat_conn

EXPECTED_COLUMNS = {
    'id', 'alias_type', 'scope', 'alias_value', 'alias_normalized',
    'uid', 'object_type', 'status', 'reason', 'created_at', 'tenant_id',
}


def test_migrate_and_verify_are_idempotent(tmp_path):
    conn = new_compat_conn('v351.db', tmp_path=tmp_path)
    try:
        assert v351.migrate_conn(conn) is True
        conn.commit()
        assert v351.verify_conn(conn) is True
        # 二次执行仍成功（CREATE ... IF NOT EXISTS）
        assert v351.migrate_conn(conn) is True
        conn.commit()
        assert v351.verify_conn(conn) is True

        assert has_table(conn, 'collab_identity_alias')
        assert EXPECTED_COLUMNS <= set(table_columns(conn, 'collab_identity_alias'))

        indexes = set(all_index_names(conn))
        assert {'uq_identity_alias', 'idx_identity_alias_uid',
                'idx_identity_alias_uid_status'} <= indexes
        if not getattr(conn, 'is_pg_shim', False):
            sql_map = {row[0]: row[1] for row in conn.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type='index' AND tbl_name='collab_identity_alias'")}
            unique_sql = (sql_map['uq_identity_alias'] or '').lower()
            assert 'unique' in unique_sql
            assert 'tenant_id' in unique_sql
    finally:
        conn.close()
