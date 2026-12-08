# -*- coding: utf-8 -*-
"""成员对账作业测试（Q11 M1-1，只读）。

测试入口::

    python d:\\filework\\test.py --file meta/tests/service/test_membership_reconcile.py
"""
import pytest

from meta.jobs import membership_reconcile as job
from meta.tests.factories import _hcm_helpers as hcm

_WRITE_HEADS = ('INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'CREATE', 'DROP', 'ALTER')


class _ReadOnlySpy:
    """拦截写语句，证明对账作业在执行期间无写事务。"""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=None):
        head = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ''
        if head in _WRITE_HEADS:
            raise AssertionError('对账作业不得写入: %s' % sql)
        return self._conn.execute(sql, params if params is not None else [])

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture()
def conn():
    connection = hcm.connect()
    hcm.create_hcm_core_schema(connection)
    yield connection
    hcm.close(connection)


def _seed(conn):
    hcm.seed(conn, 'org_unit', [
        {'id': 10, 'code': 'R&D', 'name': '研发部', 'security_org_id': 900},
        {'id': 11, 'code': 'OPS', 'name': '运营部', 'security_org_id': None},
        {'id': 12, 'code': 'SALES', 'name': '销售部', 'security_org_id': 901},
    ])
    hcm.seed(conn, 'employees', [
        {'id': 1, 'user_id': 101},
        {'id': 2, 'user_id': 102},
        {'id': 3, 'user_id': None},
        {'id': 4, 'user_id': 104},
        {'id': 5, 'user_id': 105},
        {'id': 6, 'user_id': 106},
    ])
    hcm.seed(conn, 'employment', [
        {'id': 1, 'employee_id': 1, 'status': 'active'},
        {'id': 2, 'employee_id': 2, 'status': 'active'},
        {'id': 3, 'employee_id': 3, 'status': 'active'},
        {'id': 4, 'employee_id': 4, 'status': 'active'},
        {'id': 5, 'employee_id': 5, 'status': 'ended'},
        {'id': 6, 'employee_id': 6, 'status': 'active'},
        {'id': 7, 'employee_id': 1, 'status': 'active'},
    ])
    hcm.seed(conn, 'assignment', [
        # 主职、在岗、已生效
        {'id': 1, 'employment_id': 1, 'org_unit_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        # 主职 → 另一个安全组织
        {'id': 2, 'employment_id': 2, 'org_unit_id': 12, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        # 员工无 user_id
        {'id': 3, 'employment_id': 3, 'org_unit_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        # 期望有、org_members 缺失
        {'id': 4, 'employment_id': 4, 'org_unit_id': 12, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        # employment 已结束 → 排除
        {'id': 5, 'employment_id': 5, 'org_unit_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        # 未生效（未来）→ 排除
        {'id': 6, 'employment_id': 6, 'org_unit_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2027-01-01',
         'effective_end_date': None},
        # 非主职 → 排除
        {'id': 7, 'employment_id': 7, 'org_unit_id': 12, 'is_primary': 0,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
        # 已结束的任职 → 排除
        {'id': 8, 'employment_id': 1, 'org_unit_id': 12, 'is_primary': 1,
         'status': 'ended', 'effective_start_date': '2025-01-01',
         'effective_end_date': '2025-12-31'},
        # 组织未映射 → unmapped_org_unit
        {'id': 9, 'employment_id': 1, 'org_unit_id': 11, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': None},
    ])
    hcm.seed(conn, 'org_members', [
        {'user_id': 101, 'org_id': 900},   # 正确
        {'user_id': 102, 'org_id': 999},   # orphan（期望是 901）
    ])


def test_full_diff_categories(conn):
    _seed(conn)

    report = job.run(conn, as_of='2026-12-08')

    assert report['as_of'] == '2026-12-08'
    assert report['counts'] == {
        'missing_in_members': 2,
        'orphan_in_members': 1,
        'unmapped_org_unit': 1,
        'employee_without_user': 1,
    }
    assert report['samples']['missing_in_members'] == [
        {'user_id': 102, 'org_id': 901},
        {'user_id': 104, 'org_id': 901},
    ]
    assert report['samples']['orphan_in_members'] == [
        {'user_id': 102, 'org_id': 999}
    ]
    assert report['samples']['unmapped_org_unit'] == [
        {'org_unit_id': 11, 'code': 'OPS'}
    ]
    assert report['samples']['employee_without_user'] == [3]
    assert report['totals']['unexplained'] == 0


def test_run_is_reproducible(conn):
    _seed(conn)

    first = job.dumps(job.run(conn, as_of='2026-12-08'))
    second = job.dumps(job.run(conn, as_of='2026-12-08'))

    assert first == second


def test_no_write_statements_during_run(conn):
    _seed(conn)

    report = job.run(_ReadOnlySpy(conn), as_of='2026-12-08')

    assert 'error' not in report
    assert report['totals']['unexplained'] == 0


def test_effective_end_boundary_includes_as_of(conn):
    _seed(conn)
    hcm.seed(conn, 'assignment', [
        # 最后一天恰为 as_of → 计入
        {'id': 20, 'employment_id': 2, 'org_unit_id': 10, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': '2026-12-08'},
        # 前一天结束 → 排除
        {'id': 21, 'employment_id': 4, 'org_unit_id': 12, 'is_primary': 1,
         'status': 'active', 'effective_start_date': '2026-01-01',
         'effective_end_date': '2026-12-07'},
    ])

    report = job.run(conn, as_of='2026-12-08')

    # (102, 900) 来自到期日恰为 as_of 的任职
    assert {'user_id': 102, 'org_id': 900} in report['samples']['missing_in_members']


def test_limit_truncates_samples_not_totals(conn):
    _seed(conn)

    report = job.run(conn, as_of='2026-12-08', limit=0)

    assert report['samples']['missing_in_members'] == []
    assert report['totals']['missing_in_members'] == 2


def test_tenant_isolation():
    connection = hcm.connect()
    try:
        hcm.create_hcm_core_schema(connection, with_tenant=True)
        hcm.seed(connection, 'org_unit', [
            {'id': 10, 'code': 'R&D', 'name': '研发部',
             'security_org_id': 900, 'tenant_id': 1},
            {'id': 11, 'code': 'R&D2', 'name': '研发二部',
             'security_org_id': 901, 'tenant_id': 2},
        ])
        hcm.seed(connection, 'employees', [
            {'id': 1, 'user_id': 101, 'tenant_id': 1},
            {'id': 2, 'user_id': 102, 'tenant_id': 2},
        ])
        hcm.seed(connection, 'employment', [
            {'id': 1, 'employee_id': 1, 'status': 'active', 'tenant_id': 1},
            {'id': 2, 'employee_id': 2, 'status': 'active', 'tenant_id': 2},
        ])
        hcm.seed(connection, 'assignment', [
            {'id': 1, 'employment_id': 1, 'org_unit_id': 10, 'is_primary': 1,
             'status': 'active', 'effective_start_date': '2026-01-01',
             'tenant_id': 1},
            {'id': 2, 'employment_id': 2, 'org_unit_id': 11, 'is_primary': 1,
             'status': 'active', 'effective_start_date': '2026-01-01',
             'tenant_id': 2},
        ])
        hcm.seed(connection, 'org_members', [
            {'user_id': 101, 'org_id': 900, 'tenant_id': 1},
            {'user_id': 102, 'org_id': 901, 'tenant_id': 2},
        ])

        report = job.run(connection, tenant=2, as_of='2026-12-08')

        assert report['expected_count'] == 1
        assert report['actual_count'] == 1
        assert report['totals']['missing_in_members'] == 0
        assert report['totals']['orphan_in_members'] == 0
    finally:
        hcm.close(connection)


def test_missing_tables_returns_error():
    connection = hcm.connect()
    try:
        report = job.run(connection, as_of='2026-12-08')
        assert report['error'] == 'tables_missing'
        assert 'employment' in report['tables']
    finally:
        hcm.close(connection)