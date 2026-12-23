# -*- coding: utf-8 -*-
"""v483 服务目录 seed 测试（T2）。

依据:
  docs/specs/tasks-hcm-self-service-portal-2026-12-09.md §3（T2）
  docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md §4.3

策略:
  · 用临时 SQLite 真库执行迁移，不 mock SQL；
  · 重点守幂等：重复执行行数不变、人工调整不被覆盖、按租户判重；
  · 不信任脚本自报，所有断言直接查库。
"""
# ALLOW_RAW_SQL: 迁移 seed 测试针对隔离临时库，必须直连验证幂等与租户判重，
# 不适用 UserFactory/SubscriptionFactory（后者绑定应用测试库与业务假数据）。
import sqlite3

import pytest

from meta.migrations import v483__hcm_self_service_portal as v483
from meta.core.tenancy import DEFAULT_TENANT_ID

pytestmark = pytest.mark.unit

_SEED_CODES = {row[0] for row in v483.CATALOG_SEEDS}

_DDL = """
CREATE TABLE service_catalog_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    default_priority TEXT NOT NULL DEFAULT 'medium',
    requires_approval INTEGER NOT NULL DEFAULT 0,
    approval_policy TEXT,
    description TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now')),
    UNIQUE (tenant_id, code)
);
"""


def _make_db(tmp_path):
    db_path = tmp_path / 'portal_seed.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(_DDL)
    conn.commit()
    conn.close()
    return db_path


def _rows(db_path, tenant_id=DEFAULT_TENANT_ID):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            'SELECT code, name, status, requires_approval, approval_policy, '
            'default_priority FROM service_catalog_items WHERE tenant_id = ? '
            'ORDER BY code', [tenant_id]).fetchall()
    finally:
        conn.close()


def test_seed_writes_three_catalog_items(tmp_path):
    db_path = _make_db(tmp_path)
    assert v483.migrate(db_path) is True
    rows = _rows(db_path)
    assert {row[0] for row in rows} == _SEED_CODES
    assert len(rows) == 3


def test_seed_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    v483.migrate(db_path)
    v483.migrate(db_path)
    assert len(_rows(db_path)) == 3


def test_manual_edit_is_not_overwritten(tmp_path):
    db_path = _make_db(tmp_path)
    v483.migrate(db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "UPDATE service_catalog_items SET name = '人工改名', "
        "status = 'inactive' WHERE tenant_id = ? AND code = 'HR_PROFILE_CHANGE'",
        [DEFAULT_TENANT_ID])
    conn.commit()
    conn.close()

    v483.migrate(db_path)
    rows = {row[0]: row for row in _rows(db_path)}
    assert rows['HR_PROFILE_CHANGE'][1] == '人工改名'
    assert rows['HR_PROFILE_CHANGE'][2] == 'inactive'
    assert len(rows) == 3


def test_seed_scoped_by_tenant(tmp_path):
    db_path = _make_db(tmp_path)
    other_tenant = DEFAULT_TENANT_ID + 1
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO service_catalog_items (tenant_id, code, name, status) "
        "VALUES (?, 'HR_EMPLOYMENT_CERT', '他租户同名', 'active')",
        [other_tenant])
    conn.commit()
    conn.close()

    v483.migrate(db_path)
    assert len(_rows(db_path)) == 3
    assert len(_rows(db_path, other_tenant)) == 1


def test_qualification_renewal_is_inactive(tmp_path):
    db_path = _make_db(tmp_path)
    v483.migrate(db_path)
    rows = {row[0]: row for row in _rows(db_path)}
    assert rows['HR_QUALIFICATION_RENEWAL'][2] == 'inactive'
    assert rows['HR_PROFILE_CHANGE'][2] == 'active'
    assert rows['HR_EMPLOYMENT_CERT'][2] == 'active'
    assert rows['HR_PROFILE_CHANGE'][3] == 1
    assert rows['HR_EMPLOYMENT_CERT'][3] == 1


def test_verify_and_rollback(tmp_path):
    db_path = _make_db(tmp_path)
    v483.migrate(db_path)
    assert v483.verify(db_path) is True

    assert v483.rollback(db_path) is True
    assert _rows(db_path) == []
    assert v483.verify(db_path) is False


def test_migrate_requires_catalog_table(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()
    with pytest.raises(RuntimeError):
        v483.migrate(db_path)


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
