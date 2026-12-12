# -*- coding: utf-8 -*-
"""M3-2c：席位绑定与临时授权的调动语义。

固化测试矩阵（规格 §M3-2c）：
  - 调岗后旧权限消失、新人接任获得
  - transfer 不继承旧席位权限
  - 临时授权随旧 assignment 结束失效（人走权限留）
  - 兼岗不触发 position 席位角色，但可挂临时授权
  - 四来源影子比对无 ``extra_unexplained``
"""
from meta.core.permission_grant_resolver import (
    resolve_permission_set_ids,
    resolve_permission_set_ids_by_source,
)
from meta.jobs import permission_resolver_shadow as shadow
from meta.tests.factories import _permission_grant_helpers as h

_AS_OF_BEFORE_TRANSFER = '2026-06-01'
_AS_OF_AFTER_TRANSFER = '2026-07-15'


def _make_ds():
    conn = h.connect()
    h.create_grant_schema(conn, with_position=True, with_assignment=True)
    return conn


def _seed_people(conn):
    h.seed(conn, 'employees', [{'id': 1, 'user_id': 7}, {'id': 2, 'user_id': 8}])
    h.seed(conn, 'employment', [
        {'id': 1, 'employee_id': 1, 'status': 'active'},
        {'id': 2, 'employee_id': 2, 'status': 'active'},
    ])


def _seed_transfer_scenario(conn):
    """用户 7 从职位 10 调到职位 11，用户 8 接任职位 10。"""
    _seed_people(conn)
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'position_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': '2026-06-30'},
        {'id': 2, 'employment_id': 1, 'position_id': 11, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-07-01',
         'effective_end_date': None},
        {'id': 3, 'employment_id': 2, 'position_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-07-01',
         'effective_end_date': None},
    ])
    h.seed(conn, 'position_permission_sets', [
        {'position_id': 10, 'permission_set_id': 201},
        {'position_id': 11, 'permission_set_id': 202},
    ])


def test_transfer_old_position_permission_disappears():
    conn = _make_ds()
    _seed_transfer_scenario(conn)

    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_BEFORE_TRANSFER, include=('position',)) == [201]
    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER, include=('position',)) == [202]


def test_successor_gets_position_permission():
    conn = _make_ds()
    _seed_transfer_scenario(conn)

    assert resolve_permission_set_ids(
        conn, 8, as_of=_AS_OF_AFTER_TRANSFER, include=('position',)) == [201]


def test_transfer_does_not_inherit_old_position_permission():
    conn = _make_ds()
    _seed_transfer_scenario(conn)

    after = resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER, include=('position', 'assignment'))
    assert after == [202]


def test_old_assignment_grant_expires_after_transfer():
    conn = _make_ds()
    _seed_transfer_scenario(conn)
    h.seed(conn, 'assignment_permission_grant', [
        {'id': 1, 'assignment_id': 1, 'permission_set_id': 301,
         'expires_at': '2026-12-31 23:59:59'},
    ])

    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_BEFORE_TRANSFER, include=('assignment',)) == [301]
    # 旧任职结束后，挂在旧 assignment 上的临时授权自动失效
    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER, include=('assignment',)) == []


def test_secondary_assignment_does_not_trigger_position_role():
    conn = _make_ds()
    _seed_people(conn)
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'position_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        {'id': 2, 'employment_id': 1, 'position_id': 11, 'is_primary': 0,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
    ])
    h.seed(conn, 'position_permission_sets', [
        {'position_id': 10, 'permission_set_id': 201},
        {'position_id': 11, 'permission_set_id': 202},
    ])
    # 兼岗可挂临时授权
    h.seed(conn, 'assignment_permission_grant', [
        {'id': 1, 'assignment_id': 2, 'permission_set_id': 303,
         'expires_at': '2026-12-31 23:59:59'},
    ])

    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER, include=('position',)) == [201]
    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER, include=('assignment',)) == [303]
    assert resolve_permission_set_ids(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER,
        include=('position', 'assignment')) == [201, 303]


def test_shadow_four_sources_have_no_extra_unexplained():
    conn = _make_ds()
    h.seed(conn, 'users', [{'id': 7}])
    _seed_people(conn)
    h.seed(conn, 'assignment', [
        {'id': 1, 'employment_id': 1, 'position_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
    ])
    h.seed(conn, 'position_permission_sets', [{'position_id': 10, 'permission_set_id': 201}])
    h.seed(conn, 'orgs', [{'id': 1, 'name': '公司', 'parent_id': None}])
    h.seed(conn, 'org_members', [{'user_id': 7, 'org_id': 1}])
    h.seed(conn, 'org_permission_sets', [{'org_id': 1, 'permission_set_id': 101}])
    h.seed(conn, 'user_permission_sets', [{'user_id': 7, 'permission_set_id': 103}])
    h.seed(conn, 'assignment_permission_grant', [
        {'id': 1, 'assignment_id': 1, 'permission_set_id': 301,
         'expires_at': '2026-12-31 23:59:59'},
    ])

    sources = resolve_permission_set_ids_by_source(
        conn, 7, as_of=_AS_OF_AFTER_TRANSFER)
    assert sources['position'] == {201}
    assert sources['assignment'] == {301}

    report = shadow.run(conn, as_of=_AS_OF_AFTER_TRANSFER)
    assert report['users_scanned'] == 1
    totals = report['classification_totals']
    assert totals['extra_unexplained'] == 0
    assert totals['missing_position'] > 0
    assert totals['missing_assignment'] > 0