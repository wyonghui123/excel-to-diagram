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


# --- P2 PG 兼容（批 67）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
