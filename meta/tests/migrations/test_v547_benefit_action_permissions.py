# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在临时库手写 permissions 最小 DDL。
"""v547：福利动作权限码（参保终止 / 福利缴费生成）。"""

import pytest

from meta.migrations import v547__hcm_benefit_action_permissions as v547
from meta.tests import test_db_support as _tds

DDL = [
    'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code VARCHAR(120) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL)',
]


@pytest.fixture
def conn(tmp_path):
    c = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        c.execute(ddl)
    c.commit()
    yield c
    c.close()


def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def test_权限码登记齐备(conn):
    assert v547.migrate_conn(conn) is True
    codes = {row[0] for row in _rows(conn, 'SELECT code FROM permissions')}
    assert {code for code, _name in v547.PERMISSION_CODES} <= codes
    assert 'benefit_enrollment:terminate' in codes
    assert 'benefit_contribution:generate' in codes
    assert v547.verify_conn(conn) is True


def test_重复执行幂等(conn):
    assert v547.migrate_conn(conn) is True
    assert v547.migrate_conn(conn) is True
    assert v547.verify_conn(conn) is True
    assert len(_rows(conn, 'SELECT id FROM permissions')) == len(
        v547.PERMISSION_CODES)


def test_缺表跳过(tmp_path):
    conn = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v547.migrate_conn(conn) is True
        assert v547.verify_conn(conn) is True
    finally:
        conn.close()


def test_权限码缺失不通过(conn):
    assert v547.migrate_conn(conn) is True
    conn.execute("DELETE FROM permissions WHERE code='benefit_contribution:generate'")
    conn.commit()
    assert v547.verify_conn(conn) is False


def test_回滚撤销权限码(conn):
    assert v547.migrate_conn(conn) is True
    assert v547.rollback_conn(conn) is True
    conn.commit()
    assert _rows(conn, 'SELECT code FROM permissions') == []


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
