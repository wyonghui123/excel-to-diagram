# -*- coding: utf-8 -*-
"""v351 ``collab_identity_alias`` 迁移断言（MDM-P1 FR-7）。

验证：幂等 migrate/verify、列集合、唯一索引含 tenant_id。
不需要种子 DML。
"""

import sqlite3

from meta.migrations import v351__collab_identity_alias as v351

EXPECTED_COLUMNS = {
    'id', 'alias_type', 'scope', 'alias_value', 'alias_normalized',
    'uid', 'object_type', 'status', 'reason', 'created_at', 'tenant_id',
}


def test_migrate_and_verify_are_idempotent(tmp_path):
    db_path = tmp_path / 'v351.db'
    sqlite3.connect(str(db_path)).close()

    assert v351.migrate(db_path, skip_backup=True) is True
    assert v351.verify(db_path) is True
    # 二次执行仍成功（CREATE ... IF NOT EXISTS）
    assert v351.migrate(db_path, skip_backup=True) is True
    assert v351.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(collab_identity_alias)')}
        assert EXPECTED_COLUMNS <= columns

        indexes = {row[0]: row[1] for row in conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='collab_identity_alias'")}
        assert {'uq_identity_alias', 'idx_identity_alias_uid',
                'idx_identity_alias_uid_status'} <= set(indexes)
        unique_sql = (indexes['uq_identity_alias'] or '').lower()
        assert 'unique' in unique_sql
        assert 'tenant_id' in unique_sql
    finally:
        conn.close()
