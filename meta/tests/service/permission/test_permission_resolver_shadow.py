# -*- coding: utf-8 -*-
"""影子比对作业测试（P0-1b）：分类、可复现、只读。"""
from meta.jobs import permission_resolver_shadow as job
from meta.tests.factories import _permission_grant_helpers as h


class _ReadOnlySpy:
    """拦截并记录 SQL；出现写语句立即失败。"""

    _WRITE_HEADS = ('INSERT', 'UPDATE', 'DELETE', 'REPLACE')

    def __init__(self, conn):
        self._conn = conn
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        head = sql.strip().split(None, 1)[0].upper() if sql.strip() else ''
        if head in self._WRITE_HEADS:
            raise AssertionError(f'read-only job emitted write sql: {sql}')
        return self._conn.execute(sql, params if params is not None else [])


def _build_ds():
    conn = h.connect()
    h.create_grant_schema(conn)
    h.seed(conn, 'users', [{'id': 1}, {'id': 2}])
    h.seed(conn, 'orgs', [
        {'id': 1, 'name': '公司', 'parent_id': None},
        {'id': 2, 'name': '部门', 'parent_id': 1},
    ])
    h.seed(conn, 'org_members', [{'user_id': 1, 'org_id': 2}])
    h.seed(conn, 'org_permission_sets', [
        {'org_id': 1, 'permission_set_id': 101},
        {'org_id': 2, 'permission_set_id': 102},
    ])
    h.seed(conn, 'user_permission_sets', [{'user_id': 1, 'permission_set_id': 103}])
    return conn


def test_report_classifies_known_defects():
    spy = _ReadOnlySpy(_build_ds())
    report = job.run(spy, tenant=None, as_of='2026-12-08')

    assert report['users_scanned'] == 2
    assert set(report['entries']) == set(job.LEGACY_ENTRIES)

    service = report['entries']['legacy_service']
    assert service['diff_users'][0]['user_id'] == 1
    assert service['diff_users'][0]['categories']['missing_direct'] == [103]

    runtime = report['entries']['legacy_runtime']
    runtime_categories = runtime['diff_users'][0]['categories']
    assert runtime_categories['missing_direct'] == [103]
    assert runtime_categories['missing_ancestor'] == [101]

    assert report['classification_totals']['missing_direct'] == 4
    assert report['classification_totals']['missing_ancestor'] == 1
    assert report['classification_totals']['extra_unexplained'] == 0


def test_report_is_byte_stable_and_read_only():
    spy = _ReadOnlySpy(_build_ds())
    first = job.dumps(job.run(spy, tenant=None, as_of='2026-12-08'))
    second = job.dumps(job.run(spy, tenant=None, as_of='2026-12-08'))
    assert first == second
    assert spy.statements  # 至少执行过查询
    assert all(item.lstrip().upper().startswith('SELECT')
               or item.lstrip().upper().startswith('PRAGMA')
               for item in spy.statements)


def test_limit_applies_to_sorted_users():
    spy = _ReadOnlySpy(_build_ds())
    report = job.run(spy, tenant=None, as_of='2026-12-08', limit=1)
    assert report['users_scanned'] == 1