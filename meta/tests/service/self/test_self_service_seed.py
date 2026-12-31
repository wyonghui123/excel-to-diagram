# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移种子测试在用例级隔离库建最小表并直连验证幂等。
# ALLOW_RAW_SQL: 迁移 seed 测试针对隔离库，必须直连验证幂等与租户判重，
# 不适用 UserFactory/SubscriptionFactory（后者绑定应用测试库与业务假数据）。
"""v483 服务目录 seed 测试（T2）。

依据:
  docs/specs/tasks-hcm-self-service-portal-2026-12-09.md §3（T2）
  docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md §4.3

策略:
  · 用隔离库执行迁移，不 mock SQL；
  · 重点守幂等：重复执行行数不变、人工调整不被覆盖、按租户判重；
  · 不信任脚本自报，所有断言直接查库。
"""
import pytest

from meta.migrations import v483__hcm_self_service_portal as v483
from meta.core.tenancy import DEFAULT_TENANT_ID
from meta.tests.test_db_support import new_compat_conn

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
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant_id, code)
)
"""


def _make_db(tmp_path):
    conn = new_compat_conn('portal_seed.db', tmp_path=tmp_path)
    conn.execute(_DDL)
    conn.commit()
    return conn


def _rows(conn, tenant_id=DEFAULT_TENANT_ID):
    return conn.execute(
        'SELECT code, name, status, requires_approval, approval_policy, '
        'default_priority FROM service_catalog_items WHERE tenant_id = ? '
        'ORDER BY code', [tenant_id]).fetchall()


def test_seed_writes_three_catalog_items(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v483.migrate_conn(conn) is True
        rows = _rows(conn)
        assert {row[0] for row in rows} == _SEED_CODES
        assert len(rows) == 3
    finally:
        conn.close()


def test_seed_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    try:
        v483.migrate_conn(conn)
        v483.migrate_conn(conn)
        assert len(_rows(conn)) == 3
    finally:
        conn.close()


def test_manual_edit_is_not_overwritten(tmp_path):
    conn = _make_db(tmp_path)
    try:
        v483.migrate_conn(conn)
        conn.execute(
            "UPDATE service_catalog_items SET name = '人工改名', "
            "status = 'inactive' WHERE tenant_id = ? AND code = 'HR_PROFILE_CHANGE'",
            [DEFAULT_TENANT_ID])
        conn.commit()

        v483.migrate_conn(conn)
        rows = {row[0]: row for row in _rows(conn)}
        assert rows['HR_PROFILE_CHANGE'][1] == '人工改名'
        assert rows['HR_PROFILE_CHANGE'][2] == 'inactive'
        assert len(rows) == 3
    finally:
        conn.close()


def test_seed_scoped_by_tenant(tmp_path):
    conn = _make_db(tmp_path)
    other_tenant = DEFAULT_TENANT_ID + 1
    try:
        conn.execute(
            "INSERT INTO service_catalog_items (tenant_id, code, name, status) "
            "VALUES (?, 'HR_EMPLOYMENT_CERT', '他租户同名', 'active')",
            [other_tenant])
        conn.commit()

        v483.migrate_conn(conn)
        assert len(_rows(conn)) == 3
        assert len(_rows(conn, other_tenant)) == 1
    finally:
        conn.close()


def test_qualification_renewal_is_inactive(tmp_path):
    conn = _make_db(tmp_path)
    try:
        v483.migrate_conn(conn)
        rows = {row[0]: row for row in _rows(conn)}
        assert rows['HR_QUALIFICATION_RENEWAL'][2] == 'inactive'
        assert rows['HR_PROFILE_CHANGE'][2] == 'active'
        assert rows['HR_EMPLOYMENT_CERT'][2] == 'active'
        assert rows['HR_PROFILE_CHANGE'][3] == 1
        assert rows['HR_EMPLOYMENT_CERT'][3] == 1
    finally:
        conn.close()


def test_verify_and_rollback(tmp_path):
    conn = _make_db(tmp_path)
    try:
        v483.migrate_conn(conn)
        assert v483.verify_conn(conn) is True

        assert v483.rollback_conn(conn) is True
        assert _rows(conn) == []
        assert v483.verify_conn(conn) is False
    finally:
        conn.close()


def test_migrate_requires_catalog_table(tmp_path):
    conn = new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        with pytest.raises(RuntimeError):
            v483.migrate_conn(conn)
    finally:
        conn.close()
