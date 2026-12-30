# -*- coding: utf-8 -*-
"""[2026-12-04] CRM P0 数据权限：self 与 department_tree 行级可见性。

依据: docs/specs/spec-crm-platform-2026-12-04.md §10 ⑥ / §14.6
      crm_leads 声明 org_scope(mode=direct, field=org_id)，
      行级范围由 employee_data_scopes 条件模板决定。

运行: python d:\\filework\\test.py --file meta/tests/api/test_crm_permissions.py
"""
# ALLOW_SQLITE_SYNTAX: 数据权限条件模板最小表 DDL 经 new_compat_conn 翻译到 PG，双后端已验证
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.services.condition_permission_service import ConditionPermissionService
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


class _DS:
    """最小数据源：ConditionPermissionService 只需要 execute 返回游标。"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or ())

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or ())
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _build_db():
    """销售组织 10(总部) ├─ 11(华东) ； 20(华南，平级)。"""
    conn = new_compat_conn('crm_permissions.db')
    conn.executescript('''
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            username TEXT,
            department_id INTEGER,
            organization_id INTEGER
        );
        CREATE TABLE departments (
            id INTEGER PRIMARY KEY,
            name TEXT,
            parent_id INTEGER
        );
        CREATE TABLE employee_data_scopes (
            id INTEGER PRIMARY KEY,
            code TEXT UNIQUE,
            name TEXT,
            condition_template TEXT,
            status TEXT DEFAULT 'active'
        );
        CREATE TABLE crm_leads (
            id INTEGER PRIMARY KEY,
            lead_no TEXT,
            name TEXT,
            owner_user_id INTEGER,
            org_id INTEGER
        );

        INSERT INTO departments (id, name, parent_id) VALUES
            (10, '销售总部', NULL),
            (11, '华东组', 10),
            (20, '华南组', NULL);
        INSERT INTO users (id, username, department_id, organization_id) VALUES
            (1, 'sales_a', 11, 1),
            (2, 'sales_b', 20, 1),
            (3, 'manager', 10, 1);
        INSERT INTO employee_data_scopes (code, name, condition_template, status)
        VALUES
            ('self', '本人', 'owner_user_id = :user_id', 'active'),
            ('department_tree', '本部门及下级',
             'org_id IN (:user_department_tree)', 'active');
        INSERT INTO crm_leads (lead_no, name, owner_user_id, org_id) VALUES
            ('LEAD-A', 'A 的线索', 1, 11),
            ('LEAD-B', 'B 的线索', 2, 20);
    ''')
    return conn


def _visible_leads(conn, condition):
    rows = conn.execute(
        'SELECT lead_no FROM crm_leads WHERE %s ORDER BY lead_no' % condition
    ).fetchall()
    return [row[0] for row in rows]


def _service(conn):
    return ConditionPermissionService(_DS(conn))


def test_self_scope_hides_peer_lead():
    conn = _build_db()
    try:
        condition = _service(conn).resolve_employee_scope_condition(1, 'self')
        assert condition == 'owner_user_id = 1'
        assert _visible_leads(conn, condition) == ['LEAD-A']
    finally:
        conn.close()


def test_department_tree_scope_sees_subordinate_lead():
    conn = _build_db()
    try:
        condition = _service(conn).resolve_employee_scope_condition(
            3, 'department_tree')
        assert condition is not None and 'org_id IN' in condition
        # 主管 dept=10，可见 10 与下级 11；华南 20 不属其树
        assert _visible_leads(conn, condition) == ['LEAD-A']
    finally:
        conn.close()