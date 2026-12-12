# -*- coding: utf-8 -*-
"""org_unit → orgs 回填作业测试（Q11 M1-0）。

测试入口::

    python d:\\filework\\test.py --file meta/tests/service/org/test_org_unit_security_org_mapping.py
"""
import pytest

from meta.jobs import org_unit_security_org_backfill as job
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture()
def conn():
    connection = hcm.connect()
    hcm.create_org_unit_schema(connection, with_tenant=True)
    yield connection
    hcm.close(connection)


def _security_org_id(conn, org_unit_id):
    row = conn.execute(
        'SELECT security_org_id FROM org_unit WHERE id = ?', [org_unit_id]
    ).fetchone()
    return row[0] if row else None


def _seed_basic(conn):
    hcm.seed(conn, 'orgs', [
        {'id': 1, 'code': 'R&D', 'name': '研发'},
        {'id': 2, 'code': 'SALES', 'name': '销售'},
    ])
    hcm.seed(conn, 'org_unit', [
        {'id': 10, 'code': 'R&D', 'name': '研发部', 'tenant_id': 1},
        {'id': 11, 'code': 'SALES', 'name': '销售部', 'tenant_id': 1},
        {'id': 12, 'code': 'UNKNOWN', 'name': '未知部', 'tenant_id': 1},
    ])


def test_dry_run_does_not_write(conn):
    _seed_basic(conn)

    report = job.run(conn, tenant=1)

    assert report['apply'] is False
    assert report['total'] == 3
    assert report['matched'] == 2
    assert report['applied'] == 0
    assert report['null_after'] == 3
    assert report['gate_g1_passed'] is False
    assert report['unmatched'] == [{
        'org_unit_id': 12, 'code': 'UNKNOWN',
        'reason': 'no_orgs_code_match',
    }]
    assert _security_org_id(conn, 10) is None
    assert _security_org_id(conn, 11) is None


def test_apply_is_idempotent_and_gate_requires_full_mapping(conn):
    _seed_basic(conn)

    first = job.run(conn, tenant=1, apply=True)
    assert first['applied'] == 2
    assert first['gate_g1_passed'] is False
    assert _security_org_id(conn, 10) == 1
    assert _security_org_id(conn, 11) == 2
    assert _security_org_id(conn, 12) is None

    hcm.seed(conn, 'orgs', [{'id': 3, 'code': 'UNKNOWN', 'name': '未知部安全组织'}])
    second = job.run(conn, tenant=1, apply=True)
    assert second['applied'] == 1
    assert second['gate_g1_passed'] is True
    assert second['non_null_ratio'] == 1.0
    assert _security_org_id(conn, 12) == 3

    third = job.run(conn, tenant=1, apply=True)
    assert third['applied'] == 0
    assert third['unmapped'] == 0
    assert third['gate_g1_passed'] is True


def test_ambiguous_code_is_not_written(conn):
    hcm.seed(conn, 'orgs', [
        {'id': 1, 'code': 'DUP', 'name': '安全组织 A'},
        {'id': 2, 'code': 'DUP', 'name': '安全组织 B'},
    ])
    hcm.seed(conn, 'org_unit', [
        {'id': 20, 'code': 'DUP', 'name': '人事组织', 'tenant_id': 1},
    ])

    report = job.run(conn, tenant=1, apply=True)

    assert report['applied'] == 0
    assert report['ambiguous'] == [{
        'org_unit_id': 20, 'code': 'DUP',
        'orgs_ids': [1, 2], 'reason': 'multiple_orgs_code_match',
    }]
    assert _security_org_id(conn, 20) is None
    assert report['gate_g1_passed'] is False


def test_dangling_mapping_blocks_gate(conn):
    hcm.seed(conn, 'org_unit', [
        {'id': 30, 'code': 'R&D', 'name': '研发部',
         'security_org_id': 99, 'tenant_id': 1},
    ])

    report = job.run(conn, tenant=1)

    assert report['dangling'] == [{'org_unit_id': 30, 'security_org_id': 99}]
    assert report['gate_g1_passed'] is False


def test_tenant_isolation(conn):
    hcm.seed(conn, 'orgs', [{'id': 1, 'code': 'R&D', 'name': '研发'}])
    hcm.seed(conn, 'org_unit', [
        {'id': 40, 'code': 'R&D', 'name': '研发部', 'tenant_id': 1},
        {'id': 41, 'code': 'R&D', 'name': '研发部', 'tenant_id': 2},
    ])

    report = job.run(conn, tenant=2, apply=True)

    assert report['total'] == 1
    assert report['applied'] == 1
    assert _security_org_id(conn, 41) == 1
    assert _security_org_id(conn, 40) is None


def test_missing_table_returns_error():
    connection = hcm.connect()
    try:
        report = job.run(connection, tenant=1)
        assert report == {'error': 'org_unit_table_missing'}
    finally:
        hcm.close(connection)


def test_write_csv_lists_unmatched_and_ambiguous(conn, tmp_path):
    _seed_basic(conn)
    report = job.run(conn, tenant=1)

    target = tmp_path / 'unmatched.csv'
    job.write_csv(report, str(target))

    text = target.read_text(encoding='utf-8')
    assert 'org_unit_id,code,reason,orgs_ids' in text
    assert '12,UNKNOWN,no_orgs_code_match' in text