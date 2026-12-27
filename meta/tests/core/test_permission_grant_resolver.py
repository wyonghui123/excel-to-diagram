# -*- coding: utf-8 -*-
"""有效权限集解析器单测（P0-1a / P0-1c）。

覆盖矩阵：4 来源 ×（生效 / 未生效 / 过期）×（含祖先 / 不含祖先）。
"""
from datetime import date

import pytest

from meta.core.permission_grant_resolver import (
    resolve_permission_codes,
    resolve_permission_set_ids,
    resolve_permission_set_ids_by_source,
)
from meta.core.tenant_context import tenant_scope
from meta.tests.factories import _permission_grant_helpers as h


@pytest.fixture(autouse=True)
def _compat_tenant_guard(monkeypatch):
    """精简玩具表（org_permission_sets 等无 tenant_id 列）聚焦 4 来源解析语义。

    PG profile 默认 TENANT_GUARD_STRICT=1 会让缺失租户列的玩具表直接抛
    TenantScopeMisuseError；严格守卫契约由 test_tenant_guard_strict.py 独立覆盖。
    """
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)


def _make_ds(*, with_position: bool = False, with_assignment: bool = False,
             with_tenant: bool = False):
    conn = h.connect()
    h.create_grant_schema(
        conn,
        with_position=with_position,
        with_assignment=with_assignment,
        with_tenant=with_tenant,
    )
    return conn


def test_user_and_org_with_ancestor_chain():
    conn = _make_ds()
    h.seed(conn, 'orgs', [
        {'id': 1, 'name': '公司', 'parent_id': None},
        {'id': 2, 'name': '部门', 'parent_id': 1},
    ])
    h.seed(conn, 'org_members', [{'user_id': 7, 'org_id': 2}])
    h.seed(conn, 'org_permission_sets', [
        {'org_id': 1, 'permission_set_id': 101},
        {'org_id': 2, 'permission_set_id': 102},
    ])
    h.seed(conn, 'user_permission_sets', [{'user_id': 7, 'permission_set_id': 103}])

    assert resolve_permission_set_ids(conn, 7) == [101, 102, 103]


def test_org_only_include_filter_excludes_direct_and_ancestors_kept():
    conn = _make_ds()
    h.seed(conn, 'orgs', [
        {'id': 1, 'name': '公司', 'parent_id': None},
        {'id': 2, 'name': '部门', 'parent_id': 1},
    ])
    h.seed(conn, 'org_members', [{'user_id': 7, 'org_id': 2}])
    h.seed(conn, 'org_permission_sets', [
        {'org_id': 1, 'permission_set_id': 101},
        {'org_id': 2, 'permission_set_id': 102},
    ])
    h.seed(conn, 'user_permission_sets', [{'user_id': 7, 'permission_set_id': 103}])

    assert resolve_permission_set_ids(conn, 7, include=('org',)) == [101, 102]
    assert resolve_permission_set_ids(conn, 7, include=('user',)) == [103]
    sources = resolve_permission_set_ids_by_source(conn, 7)
    assert sources['org_ancestor'] == {101}
    assert sources['org_direct'] == {102}


def test_same_set_from_user_and_org_is_deduped():
    conn = _make_ds()
    h.seed(conn, 'orgs', [{'id': 1, 'name': '公司', 'parent_id': None}])
    h.seed(conn, 'org_members', [{'user_id': 7, 'org_id': 1}])
    h.seed(conn, 'org_permission_sets', [{'org_id': 1, 'permission_set_id': 101}])
    h.seed(conn, 'user_permission_sets', [{'user_id': 7, 'permission_set_id': 101}])

    assert resolve_permission_set_ids(conn, 7) == [101]


def test_position_source_as_of_boundaries():
    conn = _make_ds(with_position=True)
    h.seed(conn, 'employees', [{'id': 1, 'user_id': 7}])
    h.seed(conn, 'employment', [{'id': 1, 'employee_id': 1, 'status': 'active'}])
    h.seed(conn, 'assignment', [{
        'id': 1, 'employment_id': 1, 'position_id': 10, 'is_primary': 1,
        'status': 'active', 'effective_start_date': '2026-01-01',
        'effective_end_date': '2026-06-30',
    }])
    h.seed(conn, 'position_permission_sets', [{'position_id': 10, 'permission_set_id': 201}])

    assert resolve_permission_set_ids(conn, 7, as_of='2026-01-01', include=('position',)) == [201]
    assert resolve_permission_set_ids(conn, 7, as_of=date(2026, 6, 30), include=('position',)) == [201]
    assert resolve_permission_set_ids(conn, 7, as_of='2025-12-31', include=('position',)) == []
    assert resolve_permission_set_ids(conn, 7, as_of='2026-07-01', include=('position',)) == []


def test_position_source_ignores_secondary_and_inactive():
    conn = _make_ds(with_position=True)
    h.seed(conn, 'employees', [{'id': 1, 'user_id': 7}])
    h.seed(conn, 'employment', [{'id': 1, 'employee_id': 1, 'status': 'active'}])
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'position_id': 10, 'is_primary': 0,
         'status': 'active', 'effective_start_date': '2026-01-01', 'effective_end_date': None},
        {'id': 2, 'employment_id': 1, 'position_id': 11, 'is_primary': 1,
         'status': 'ended', 'effective_start_date': '2026-01-01', 'effective_end_date': None},
    ])
    h.seed(conn, 'position_permission_sets', [
        {'position_id': 10, 'permission_set_id': 201},
        {'position_id': 11, 'permission_set_id': 202},
    ])

    assert resolve_permission_set_ids(conn, 7, as_of='2026-06-01', include=('position',)) == []


def test_assignment_grant_requires_active_assignment_and_unexpired_grant():
    conn = _make_ds(with_assignment=True)
    h.seed(conn, 'employees', [{'id': 1, 'user_id': 7}])
    h.seed(conn, 'employment', [{'id': 1, 'employee_id': 1, 'status': 'active'}])
    h.seed(conn, 'assignment', [
        # 主职、有效
        {'id': 1, 'employment_id': 1, 'position_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01', 'effective_end_date': None},
        # 兼岗：临时授权可挂兼岗（M3-2c），但 position 席位角色不触发
        {'id': 2, 'employment_id': 1, 'position_id': 11, 'is_primary': 0,
         'status': 'active', 'effective_start_date': '2026-01-01', 'effective_end_date': None},
        # 已结束任职：人走 / 调岗后旧授权失效
        {'id': 3, 'employment_id': 1, 'position_id': 12, 'is_primary': 1,
         'status': 'ended', 'effective_start_date': '2026-01-01',
         'effective_end_date': '2026-06-30'},
    ])
    h.seed(conn, 'assignment_permission_grant', [
        {'id': 1, 'assignment_id': 1, 'permission_set_id': 301, 'expires_at': '2026-12-31 23:59:59'},
        {'id': 2, 'assignment_id': 1, 'permission_set_id': 302, 'expires_at': '2026-12-01 00:00:00'},
        # 到期边界：expires_at 等于 as_of 当日即失效
        {'id': 3, 'assignment_id': 1, 'permission_set_id': 303, 'expires_at': '2026-12-08 00:00:00'},
        {'id': 4, 'assignment_id': 2, 'permission_set_id': 304, 'expires_at': '2026-12-31 23:59:59'},
        {'id': 5, 'assignment_id': 3, 'permission_set_id': 305, 'expires_at': '2026-12-31 23:59:59'},
    ])

    assert resolve_permission_set_ids(conn, 7, as_of='2026-12-08', include=('assignment',)) == [301, 304]


def test_missing_tables_fail_closed():
    conn = h.connect()
    assert resolve_permission_set_ids(conn, 7) == []


def test_tenant_isolation():
    conn = _make_ds(with_tenant=True)
    h.seed(conn, 'orgs', [
        {'id': 10, 'name': '租户1组织', 'parent_id': None, 'tenant_id': 1},
        {'id': 20, 'name': '租户2组织', 'parent_id': None, 'tenant_id': 2},
    ])
    h.seed(conn, 'org_members', [
        {'user_id': 7, 'org_id': 10, 'tenant_id': 1},
        {'user_id': 8, 'org_id': 20, 'tenant_id': 2},
    ])
    h.seed(conn, 'org_permission_sets', [
        {'org_id': 10, 'permission_set_id': 401},
        {'org_id': 20, 'permission_set_id': 402},
    ])

    with tenant_scope(1):
        assert resolve_permission_set_ids(conn, 7, include=('org',)) == [401]
        assert resolve_permission_set_ids(conn, 8, include=('org',)) == []
    with tenant_scope(2):
        assert resolve_permission_set_ids(conn, 8, include=('org',)) == [402]


def test_permission_codes_from_resolved_sets():
    conn = _make_ds()
    h.seed(conn, 'orgs', [{'id': 1, 'name': '公司', 'parent_id': None}])
    h.seed(conn, 'org_members', [{'user_id': 7, 'org_id': 1}])
    h.seed(conn, 'org_permission_sets', [{'org_id': 1, 'permission_set_id': 101}])
    h.seed(conn, 'permission_sets', [{'id': 101, 'code': 'demo_admin', 'name': '演示管理员'}])
    h.seed(conn, 'permissions', [
        {'id': 1, 'code': 'demo:read'},
        {'id': 2, 'code': 'demo:write'},
    ])
    h.seed(conn, 'permission_set_permissions', [
        {'permission_set_id': 101, 'permission_id': 1},
        {'permission_set_id': 101, 'permission_id': 2},
    ])

    assert resolve_permission_codes(conn, 7) == ['demo:read', 'demo:write']
    assert resolve_permission_codes(conn, 999) == []