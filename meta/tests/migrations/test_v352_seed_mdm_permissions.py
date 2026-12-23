# -*- coding: utf-8 -*-
"""v352 ``seed_mdm_permissions`` 迁移断言（MDM-P1 单一事实复审）。

验证：6 条权限码播种、幂等、verify 覆盖缺失场景。
"""

import sqlite3

from meta.migrations import v352__seed_mdm_permissions as v352


def _make_db(tmp_path, with_table=True):
    db_path = tmp_path / 'v352.db'
    conn = sqlite3.connect(str(db_path))
    if with_table:
        conn.execute(
            'CREATE TABLE permissions ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code VARCHAR(200) UNIQUE NOT NULL, '
            'name VARCHAR(200) NOT NULL, '
            'resource_type VARCHAR(200), action VARCHAR(200), '
            "scope VARCHAR(200) DEFAULT 'all')")
    conn.commit()
    conn.close()
    return db_path


def _codes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute('SELECT code FROM permissions')}
    finally:
        conn.close()


def test_migrate_seeds_all_codes_and_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    assert v352.migrate(db_path, skip_backup=True) is True
    assert v352.verify(db_path) is True
    assert {code for code, _ in v352.SEED} <= _codes(db_path)

    # 二次执行 no-op，不产生重复
    assert v352.migrate(db_path, skip_backup=True) is True
    conn = sqlite3.connect(str(db_path))
    try:
        total = conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0]
    finally:
        conn.close()
    assert total == len(v352.SEED)


def test_verify_fails_when_code_missing(tmp_path):
    db_path = _make_db(tmp_path)

    assert v352.verify(db_path) is False
    v352.migrate(db_path, skip_backup=True)
    assert v352.verify(db_path) is True


def test_migrate_skips_when_permissions_table_absent(tmp_path):
    db_path = _make_db(tmp_path, with_table=False)

    assert v352.migrate(db_path, skip_backup=True) is True
    assert v352.verify(db_path) is False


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
