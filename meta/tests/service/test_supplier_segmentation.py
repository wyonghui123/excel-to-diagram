# -*- coding: utf-8 -*-
"""供应商分级只读投影（SEG-R01~SEG-R05）。

夹具直插供应商关系 / 采购订单 / 资质，模拟既有数据；服务本身只读。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.services import supplier_segmentation_service as seg  # noqa: E402
from meta.services.supplier_segmentation_service import (  # noqa: E402
    ERROR_RELATION_NOT_FOUND,
    SupplierSegmentationError,
    SupplierSegmentationService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

TODAY = date(2026, 12, 5)


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(
        conn, ['party_relations', 'purchase_orders', 'supplier_qualifications'],
        backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _relation(conn, party_id, stage='qualified', le_org_id=10):
    cursor = conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, le_org_id, lifecycle_stage) "
        "VALUES (1, ?, 'vendor', 'external', ?, ?)",
        (party_id, le_org_id, stage))
    return cursor.lastrowid


def _po(conn, party_id, amount, order_date='2026-06-01', status='confirmed'):
    conn.execute(
        'INSERT INTO purchase_orders '
        '(order_no, order_date, status, supplier_party_id, org_id, '
        ' purchase_org_id, currency_id, gross_amount) '
        'VALUES (?, ?, ?, ?, 1, 1, 1, ?)',
        ('PO-%s-%s-%s' % (party_id, order_date, status),
         order_date, status, party_id, amount))


def _qual(conn, relation_id, status):
    conn.execute(
        'INSERT INTO supplier_qualifications '
        '(party_relation_id, qualification_type_id, status) VALUES (?, 1, ?)',
        (relation_id, status))


def _spend_peers(conn):
    """四家供应商：8000 / 6000 / 1000 / 500，生命周期分别为 qualified /
    blacklisted / suspended / qualified。"""
    ids = {
        1: _relation(conn, 101, 'qualified'),
        2: _relation(conn, 102, 'blacklisted'),
        3: _relation(conn, 103, 'suspended'),
        4: _relation(conn, 104, 'qualified'),
    }
    for party_id, amount in ((101, 8000), (102, 6000), (103, 1000), (104, 500)):
        _po(conn, party_id, amount)
    return ids


# ── ABC ──

def test_abc_levels_and_share(env):
    conn, ds = env
    _spend_peers(conn)
    svc = SupplierSegmentationService(ds)

    a = svc.get_segmentation(1, as_of=TODAY)
    b = svc.get_segmentation(2, as_of=TODAY)
    c = svc.get_segmentation(3, as_of=TODAY)
    d = svc.get_segmentation(4, as_of=TODAY)

    assert a['abc']['level'] == 'A'
    assert a['abc']['rank'] == 1
    assert a['abc']['share'] == pytest.approx(8000 / 15500, abs=1e-4)
    assert a['abc']['peer_count'] == 4
    # 跨过 80% 边界的那一家仍归 A（含跨界项口径）
    assert b['abc']['level'] == 'A'
    assert c['abc']['level'] == 'B'
    assert d['abc']['level'] == 'C'
    assert a['as_of'] == TODAY.isoformat()
    assert a['version'] == seg.VERSION


def test_abc_unrated_without_transactions(env):
    conn, ds = env
    relation_id = _relation(conn, 201)
    # 窗口外、草稿、取消都不计入
    _po(conn, 201, 9999, order_date='2024-01-01')
    _po(conn, 201, 9999, status='draft')
    _po(conn, 201, 9999, status='cancelled')

    result = SupplierSegmentationService(ds).get_segmentation(
        relation_id, as_of=TODAY)

    assert result['abc'] == {
        'level': 'unrated', 'spend': 0.0, 'share': None,
        'rank': None, 'peer_count': 0,
    }


def test_abc_thresholds_from_parameters(env, monkeypatch):
    conn, ds = env
    _spend_peers(conn)

    def fake_parameter(_ds, code, default, **_kwargs):
        return {seg.ABC_A_PARAM: '0.4', seg.ABC_B_PARAM: '0.5'}.get(code, default)

    monkeypatch.setattr(seg, 'read_parameter', fake_parameter)

    result = SupplierSegmentationService(ds).get_segmentation(2, as_of=TODAY)
    assert result['abc']['level'] == 'C'


# ── Kraljic ──

def test_kraljic_quadrants(env):
    conn, ds = env
    _spend_peers(conn)
    svc = SupplierSegmentationService(ds)

    assert svc.get_segmentation(1, as_of=TODAY)['kraljic']['quadrant'] == 'leverage'
    assert svc.get_segmentation(2, as_of=TODAY)['kraljic']['quadrant'] == 'strategic'
    assert svc.get_segmentation(3, as_of=TODAY)['kraljic']['quadrant'] == 'bottleneck'
    assert svc.get_segmentation(4, as_of=TODAY)['kraljic']['quadrant'] == 'non_critical'


def test_kraljic_unknown_without_risk_input(env):
    conn, ds = env
    relation_id = _relation(conn, 301, stage=None)
    _po(conn, 301, 5000)

    result = SupplierSegmentationService(ds).get_segmentation(
        relation_id, as_of=TODAY)

    assert result['kraljic'] == {
        'quadrant': 'unknown', 'spend_percentile': None,
        'risk_percentile': None,
    }


# ── 风险等级 / 绩效 ──

def test_risk_levels_and_signals(env):
    conn, ds = env
    blacklisted = _relation(conn, 401, 'blacklisted')
    expired = _relation(conn, 402, 'qualified')
    _qual(conn, expired, 'expired')
    expiring = _relation(conn, 403, 'qualified')
    _qual(conn, expiring, 'expiring')
    prospect = _relation(conn, 404, 'prospective')
    clean = _relation(conn, 405, 'qualified')
    _qual(conn, clean, 'valid')
    svc = SupplierSegmentationService(ds)

    assert svc.get_segmentation(blacklisted)['risk'] == {
        'level': 'high', 'signals': ['BLACKLISTED']}
    assert svc.get_segmentation(expired)['risk']['level'] == 'high'
    assert 'QUALIFICATION_EXPIRED' in svc.get_segmentation(expired)['risk']['signals']
    assert svc.get_segmentation(expiring)['risk']['level'] == 'medium'
    assert svc.get_segmentation(prospect)['risk']['level'] == 'medium'
    assert svc.get_segmentation(clean)['risk'] == {'level': 'low', 'signals': []}


def test_performance_is_none_without_object(env):
    conn, ds = env
    relation_id = _relation(conn, 501)
    result = SupplierSegmentationService(ds).get_segmentation(relation_id)
    assert result['performance'] is None


# ── 边界 ──

def test_unknown_relation_raises_stable_error(env):
    _conn, ds = env
    with pytest.raises(SupplierSegmentationError) as excinfo:
        SupplierSegmentationService(ds).get_segmentation(999)
    assert excinfo.value.code == ERROR_RELATION_NOT_FOUND


def test_projection_is_read_only(env):
    conn, ds = env
    relation_id = _spend_peers(conn)[1]

    def _counts():
        return [conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
                for table in ('party_relations', 'purchase_orders',
                              'supplier_qualifications')]

    before = _counts()
    SupplierSegmentationService(ds).get_segmentation(relation_id, as_of=TODAY)
    assert _counts() == before