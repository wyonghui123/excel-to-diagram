# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例以最小 DDL 建保修/设备夹具表并写入夹具行。
"""P2-16 设备在保只读服务测试（UT-01 ~ UT-09）。"""

import pytest

from meta.core.coercion import today_str
from meta.core.tenant_context import tenant_scope
from meta.services.equipment_warranty_service import (
    EquipmentWarrantyService,
    build_warranty_warning,
    format_warranty_hint,
)
from meta.tests import test_db_support as _tds

DDL = """
CREATE TABLE equipment (
    id INTEGER PRIMARY KEY,
    equipment_no VARCHAR(64),
    name VARCHAR(128),
    org_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE parties (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128),
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE warranty_contracts (
    id INTEGER PRIMARY KEY,
    org_id INTEGER,
    contract_no VARCHAR(64),
    warranty_type VARCHAR(20),
    supplier_party_id INTEGER,
    cover_parts INTEGER DEFAULT 1,
    cover_labor INTEGER DEFAULT 1,
    coverage_scope VARCHAR(500),
    status VARCHAR(16) DEFAULT 'ACTIVE',
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE warranty_coverages (
    id INTEGER PRIMARY KEY,
    warranty_contract_id INTEGER,
    equipment_id INTEGER,
    start_date VARCHAR(32),
    end_date VARCHAR(32),
    status VARCHAR(16) DEFAULT 'ACTIVE',
    note VARCHAR(1000),
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY,
    equipment_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE work_order_equipments (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER,
    equipment_id INTEGER,
    is_primary INTEGER DEFAULT 0,
    sequence INTEGER DEFAULT 0,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE cases (
    id INTEGER PRIMARY KEY,
    source_object_type VARCHAR(64),
    source_object_id VARCHAR(64),
    tenant_id INTEGER DEFAULT 1
);
"""


def _conn():
    conn = _tds.new_compat_conn()
    conn.executescript(DDL)
    conn.commit()
    return conn


def _insert(conn, table, data):
    cols = ', '.join(data.keys())
    marks = ', '.join('?' for _ in data)
    conn.execute(
        'INSERT INTO {0} ({1}) VALUES ({2})'.format(table, cols, marks),
        list(data.values()))


def _equipment(conn, equipment_id, *, no=None, name=None, org_id=1,
               tenant_id=1):
    _insert(conn, 'equipment', {
        'id': equipment_id,
        'equipment_no': no or 'EQ-%06d' % equipment_id,
        'name': name if name is not None else '设备%s' % equipment_id,
        'org_id': org_id,
        'tenant_id': tenant_id,
    })


def _party(conn, party_id, name, *, tenant_id=1):
    _insert(conn, 'parties', {
        'id': party_id, 'name': name, 'tenant_id': tenant_id})


def _contract(conn, contract_id, *, no=None, warranty_type='EXTENDED',
              supplier_party_id=None, cover_parts=1, cover_labor=1,
              coverage_scope='整机', status='ACTIVE', org_id=1,
              tenant_id=1):
    _insert(conn, 'warranty_contracts', {
        'id': contract_id,
        'org_id': org_id,
        'contract_no': no or 'WC-%04d' % contract_id,
        'warranty_type': warranty_type,
        'supplier_party_id': supplier_party_id,
        'cover_parts': cover_parts,
        'cover_labor': cover_labor,
        'coverage_scope': coverage_scope,
        'status': status,
        'tenant_id': tenant_id,
    })


def _coverage(conn, coverage_id, contract_id, equipment_id, *,
              start='2026-01-01', end='2027-01-01', status='ACTIVE',
              note=None, tenant_id=1):
    _insert(conn, 'warranty_coverages', {
        'id': coverage_id,
        'warranty_contract_id': contract_id,
        'equipment_id': equipment_id,
        'start_date': start,
        'end_date': end,
        'status': status,
        'note': note,
        'tenant_id': tenant_id,
    })


def _commit(conn):
    conn.commit()


# ------------------------------------------------------------------ UT-01
def test_ut01_priority_extended_over_supplier_over_manufacturer_over_other():
    conn = _conn()
    _equipment(conn, 10)
    _contract(conn, 1, warranty_type='MANUFACTURER')
    _contract(conn, 2, warranty_type='OTHER')
    _contract(conn, 3, warranty_type='SUPPLIER')
    _contract(conn, 4, warranty_type='EXTENDED')
    for index, contract_id in enumerate((1, 2, 3, 4), start=1):
        _coverage(conn, index, contract_id, 10,
                  start='2026-0%s-01' % index)
    _commit(conn)

    with tenant_scope(1):
        hit = EquipmentWarrantyService(conn).find_active_coverage(
            10, on_date='2026-12-20')
    assert hit is not None
    assert hit['contract']['id'] == 4
    assert hit['contract']['warranty_type'] == 'EXTENDED'


def test_ut01_same_type_prefers_later_start_then_larger_coverage_id():
    conn = _conn()
    _equipment(conn, 11)
    _equipment(conn, 12)
    _contract(conn, 11, warranty_type='EXTENDED')
    _contract(conn, 12, warranty_type='EXTENDED')
    _contract(conn, 13, warranty_type='EXTENDED')
    _coverage(conn, 101, 11, 11, start='2026-03-01')
    _coverage(conn, 102, 12, 11, start='2026-06-01')
    _coverage(conn, 103, 11, 12, start='2026-06-01')
    _coverage(conn, 104, 12, 12, start='2026-06-01')
    _coverage(conn, 105, 13, 12, start='2026-06-01')
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        later_start = service.find_active_coverage(11, on_date='2026-12-20')
        same_start = service.find_active_coverage(12, on_date='2026-12-20')
    assert later_start['contract']['id'] == 12
    assert same_start['coverage']['id'] == 105


# ------------------------------------------------------------------ UT-02
def test_ut02_date_boundaries_inclusive_long_term_and_timestamp_suffix():
    conn = _conn()
    today = today_str()
    _contract(conn, 20, warranty_type='EXTENDED')
    _coverage(conn, 200, 20, 20, start='2026-12-20', end='2027-01-01')
    _coverage(conn, 201, 20, 21, start='2026-01-01', end='2026-12-20')
    _coverage(conn, 202, 20, 22, start='2026-12-21', end='2027-12-31')
    _coverage(conn, 203, 20, 23, start='2026-01-01', end='2026-12-19')
    _coverage(conn, 204, 20, 24, start='2026-01-01', end=None)
    _coverage(conn, 205, 20, 25, start='2026-01-01', end='')
    _coverage(conn, 206, 20, 26,
              start='2026-01-01 00:00:00', end='2026-12-20 23:59:59')
    _coverage(conn, 207, 20, 27, start=today, end=None)
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        assert service.find_active_coverage(20, on_date='2026-12-20')
        assert service.find_active_coverage(21, on_date='2026-12-20')
        assert service.find_active_coverage(22, on_date='2026-12-20') is None
        assert service.find_active_coverage(22, on_date='2026-12-21')
        assert service.find_active_coverage(23, on_date='2026-12-20') is None
        assert service.find_active_coverage(24, on_date='2026-12-20')
        assert service.find_active_coverage(25, on_date='2026-12-20')
        assert service.find_active_coverage(26, on_date='2026-12-20')
        assert service.find_active_coverage(27, on_date=None)


def test_ut02_invalid_on_date_raises_value_error():
    conn = _conn()
    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        for bad in ('2026/12/20', '2026-02-30', '2026-12-20 00:00:00',
                    '20261220'):
            with pytest.raises(ValueError):
                service.find_active_coverage(20, on_date=bad)


# ------------------------------------------------------------------ UT-03
def test_ut03_status_filters():
    conn = _conn()
    _contract(conn, 30, warranty_type='EXTENDED', status='ACTIVE')
    _coverage(conn, 300, 30, 30, status='VOID')
    _contract(conn, 31, warranty_type='EXTENDED', status='VOID')
    _coverage(conn, 301, 31, 31, status='ACTIVE')
    _contract(conn, 32, warranty_type='EXTENDED', status='VOID')
    _coverage(conn, 302, 32, 32, status='VOID')
    # 失效的 EXTENDED 不应压过有效的 MANUFACTURER
    _contract(conn, 33, warranty_type='EXTENDED', status='ACTIVE')
    _coverage(conn, 303, 33, 33, start='2026-06-01', status='VOID')
    _contract(conn, 34, warranty_type='MANUFACTURER', status='ACTIVE')
    _coverage(conn, 304, 34, 33, start='2026-01-01', status='ACTIVE')
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        assert service.find_active_coverage(30, on_date='2026-12-20') is None
        assert service.find_active_coverage(31, on_date='2026-12-20') is None
        assert service.find_active_coverage(32, on_date='2026-12-20') is None
        hit = service.find_active_coverage(33, on_date='2026-12-20')
        assert hit['contract']['id'] == 34


# ------------------------------------------------------------------ UT-04
def test_ut04_batch_dedupe_unknown_and_invalid_ids():
    conn = _conn()
    _contract(conn, 40, warranty_type='EXTENDED')
    _contract(conn, 41, warranty_type='MANUFACTURER')
    _coverage(conn, 400, 40, 40)
    _coverage(conn, 401, 41, 41)
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        result = service.find_active_coverages(
            [40, 41, 999, 40, '41'], on_date='2026-12-20')
        assert set(result.keys()) == {40, 41, 999}
        assert result[40]['contract']['id'] == 40
        assert result[41]['contract']['id'] == 41
        assert result[999] is None
        assert service.find_active_coverages([], on_date='2026-12-20') == {}
        with pytest.raises(ValueError):
            service.find_active_coverages([0], on_date='2026-12-20')
        with pytest.raises(ValueError):
            service.find_active_coverages(['abc'], on_date='2026-12-20')


# ------------------------------------------------------------------ UT-05
def test_ut05_tenant_isolation_on_all_joined_tables():
    conn = _conn()
    _party(conn, 5, '租户1维保', tenant_id=1)
    _party(conn, 6, '租户2维保', tenant_id=2)
    # tenant 2 正常命中
    _contract(conn, 50, supplier_party_id=6, tenant_id=2)
    _coverage(conn, 500, 50, 50, tenant_id=2)
    # 明细 tenant1 / 合同 tenant2（不完整）
    _contract(conn, 51, tenant_id=2)
    _coverage(conn, 501, 51, 51, tenant_id=1)
    # 明细 tenant2 / 合同 tenant1（不完整）
    _contract(conn, 52, tenant_id=1)
    _coverage(conn, 502, 52, 52, tenant_id=2)
    # 责任方跨租户：合同/明细 tenant1，party tenant2 → supplier_name 不可见
    _contract(conn, 53, supplier_party_id=6, tenant_id=1)
    _coverage(conn, 503, 53, 53, tenant_id=1)
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        assert service.find_active_coverage(50, on_date='2026-12-20') is None
        assert service.find_active_coverage(51, on_date='2026-12-20') is None
        assert service.find_active_coverage(52, on_date='2026-12-20') is None
        hit = service.find_active_coverage(53, on_date='2026-12-20')
        assert hit is not None
        assert hit['contract']['supplier_name'] is None

    with tenant_scope(2):
        service = EquipmentWarrantyService(conn)
        hit = service.find_active_coverage(50, on_date='2026-12-20')
        assert hit is not None
        assert hit['contract']['supplier_name'] == '租户2维保'
        assert service.find_active_coverage(51, on_date='2026-12-20') is None
        assert service.find_active_coverage(52, on_date='2026-12-20') is None


# ------------------------------------------------------------------ UT-06
def test_ut06_missing_tables_and_columns_fail_open():
    conn = _conn()
    conn.execute('DROP TABLE warranty_coverages')
    conn.execute('DROP TABLE warranty_contracts')
    conn.commit()

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        assert service.find_active_coverage(1, on_date='2026-12-20') is None
        assert service.find_active_coverages(
            [1, 2], on_date='2026-12-20') == {1: None, 2: None}
        summary = service.summary(on_date='2026-12-20')
        assert summary['active_equipment_count'] == 0
        assert summary['active_coverage_count'] == 0
        assert summary['expiring_count'] == 0
        assert summary['expiring'] == []
        assert summary['by_warranty_type'] == []

    # 缺列（旧库/最小夹具）同样 fail-open
    conn2 = _conn()
    conn2.execute('DROP TABLE warranty_coverages')
    conn2.execute(
        'CREATE TABLE warranty_coverages (id INTEGER PRIMARY KEY, '
        'warranty_contract_id INTEGER, equipment_id INTEGER)')
    conn2.commit()
    with tenant_scope(1):
        service2 = EquipmentWarrantyService(conn2)
        assert service2.find_active_coverage(1, on_date='2026-12-20') is None
        assert service2.summary(on_date='2026-12-20')[
            'active_coverage_count'] == 0


# ------------------------------------------------------------------ UT-07
def test_ut07_format_build_warning_and_metadata_label():
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())

    conn = _conn()
    _party(conn, 5, 'XX 维保')
    _contract(conn, 70, no='WC-2026-001', warranty_type='EXTENDED',
              supplier_party_id=5, cover_parts=1, cover_labor=1)
    _coverage(conn, 700, 70, 70, start='2026-01-01', end='2027-01-01')
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        hit = service.find_active_coverage(70, on_date='2026-12-20')
        text = format_warranty_hint(hit)
        assert hit['contract']['warranty_type_label'] == '延保'
        assert hit['contract']['is_cover_parts'] is True
        assert hit['contract']['is_cover_labor'] is True
        assert text == ('设备仍在保：延保 WC-2026-001'
                        '（责任方 XX 维保，至 2027-01-01，含备件/含人工）')

        warning = build_warranty_warning(hit)
        assert warning == {
            'code': 'EQUIPMENT_IN_WARRANTY',
            'message': text,
            'contract_id': 70,
            'contract_no': 'WC-2026-001',
            'warranty_type': 'EXTENDED',
            'end_date': '2027-01-01',
        }
        assert build_warranty_warning(None) is None

        view = service.coverage_view(70, on_date='2026-12-20')
        assert view == {
            'equipment_id': 70,
            'covered': True,
            'hit': hit,
            'text': text,
        }
        empty_view = service.coverage_view(71, on_date='2026-12-20')
        assert empty_view == {
            'equipment_id': 71,
            'covered': False,
            'hit': None,
            'text': None,
        }
        views = service.coverage_views([70, 71, 70], on_date='2026-12-20')
        assert [item['equipment_id'] for item in views] == [70, 71]


def test_ut07_text_fallbacks_supplier_long_term_and_flags():
    base_hit = {
        'contract': {
            'id': 1, 'contract_no': 'WC-X', 'warranty_type': 'MANUFACTURER',
            'warranty_type_label': '厂商原保', 'supplier_party_id': 5,
            'supplier_name': None, 'is_cover_parts': 0, 'is_cover_labor': 0,
        },
        'coverage': {'id': 1, 'start_date': '2026-01-01', 'end_date': None},
    }
    text = format_warranty_hint(base_hit)
    assert text == ('设备仍在保：厂商原保 WC-X（责任方 #5，长期有效，'
                    '不含备件/不含人工）')

    base_hit['contract']['supplier_party_id'] = None
    text_no_supplier = format_warranty_hint(base_hit)
    assert '责任方' not in text_no_supplier

    # 元数据不可用（label 缺失）回退原码
    base_hit['contract']['warranty_type_label'] = None
    assert 'MANUFACTURER' in format_warranty_hint(base_hit)


# ------------------------------------------------------------------ UT-08
def test_ut08_summary_counts_org_filter_expiring_and_distributions():
    conn = _conn()
    _party(conn, 5, 'XX 维保')
    for equipment_id, org_id in ((60, 1), (61, 1), (62, 2), (63, 1), (64, 1)):
        _equipment(conn, equipment_id, org_id=org_id)
    _contract(conn, 81, no='WC-81', warranty_type='EXTENDED',
              supplier_party_id=5, org_id=1)
    _contract(conn, 82, no='WC-82', warranty_type='MANUFACTURER',
              supplier_party_id=None, org_id=1)
    _contract(conn, 83, no='WC-83', warranty_type='SUPPLIER',
              supplier_party_id=5, org_id=2)

    _coverage(conn, 800, 81, 60, start='2026-01-01', end='2027-01-10')
    _coverage(conn, 801, 82, 60, start='2026-01-01', end=None)
    _coverage(conn, 802, 81, 61, start='2026-01-01', end='2027-02-15')
    _coverage(conn, 803, 83, 62, start='2026-01-01', end='2027-01-05')
    _coverage(conn, 804, 81, 63, start='2026-01-01', end='2026-12-20')
    _coverage(conn, 805, 82, 64, start='2026-01-01', end='2026-12-19')
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        data = service.summary(on_date='2026-12-20', expiring_days=30)
        assert data['org_id'] is None
        assert data['on_date'] == '2026-12-20'
        assert data['expiring_days'] == 30
        assert data['active_equipment_count'] == 4
        assert data['active_coverage_count'] == 5
        assert data['expiring_count'] == 3
        assert [item['equipment_id'] for item in data['expiring']] == [
            63, 62, 60]
        assert [item['days_left'] for item in data['expiring']] == [0, 16, 21]
        first = data['expiring'][2]
        assert first['equipment_no'] == 'EQ-000060'
        assert first['equipment_name'] == '设备60'
        assert first['contract_no'] == 'WC-81'
        assert first['warranty_type'] == 'EXTENDED'
        assert first['supplier_party_id'] == 5
        assert first['supplier_name'] == 'XX 维保'
        assert first['end_date'] == '2027-01-10'
        assert data['by_warranty_type'] == [
            {'warranty_type': 'EXTENDED', 'count': 3},
            {'warranty_type': 'MANUFACTURER', 'count': 1},
            {'warranty_type': 'SUPPLIER', 'count': 1},
        ]
        assert data['by_supplier'] == [
            {'supplier_party_id': 5, 'supplier_name': 'XX 维保', 'count': 4},
            {'supplier_party_id': None, 'supplier_name': None, 'count': 1},
        ]
        assert data['by_contract'] == [
            {'contract_id': 81, 'contract_no': 'WC-81', 'count': 3},
            {'contract_id': 82, 'contract_no': 'WC-82', 'count': 1},
            {'contract_id': 83, 'contract_no': 'WC-83', 'count': 1},
        ]

        by_org = service.summary(org_id=1, on_date='2026-12-20',
                                 expiring_days=30)
        assert by_org['org_id'] == 1
        assert by_org['active_equipment_count'] == 3
        assert by_org['active_coverage_count'] == 4
        assert by_org['expiring_count'] == 2
        assert [item['equipment_id'] for item in by_org['expiring']] == [
            63, 60]

        # 边界：days_left == expiring_days 包含，少 1 天不包含
        assert service.summary(
            on_date='2026-12-20', expiring_days=16)['expiring_count'] == 2
        assert service.summary(
            on_date='2026-12-20', expiring_days=15)['expiring_count'] == 1
        assert service.summary(
            on_date='2026-12-20', expiring_days=21)['expiring_count'] == 3
        assert service.summary(
            on_date='2026-12-20', expiring_days=0)['expiring_count'] == 1

        for bad in (-1, 366, 'abc', True, 30.5):
            with pytest.raises(ValueError):
                service.summary(on_date='2026-12-20', expiring_days=bad)
        with pytest.raises(ValueError):
            service.summary(org_id=0, on_date='2026-12-20')


# ------------------------------------------------------------------ UT-09
def test_ut09_entity_helpers_equipment_work_order_and_case():
    conn = _conn()
    _equipment(conn, 70, no='EQ-000070', name='泵', org_id=1)
    _equipment(conn, 71, no='EQ-000071', name='风机', org_id=2)
    _equipment(conn, 72, no='EQ-000072', name='压缩机', org_id=1)
    _equipment(conn, 73, no='EQ-000073', name='冷却塔', org_id=1)
    _insert(conn, 'work_orders', {'id': 80, 'equipment_id': 70})
    _insert(conn, 'work_orders', {'id': 81, 'equipment_id': None})
    for row_id, equipment_id, is_primary, sequence in (
            (900, 73, 0, 1),
            (901, 72, 1, 2),
            (902, 71, 1, 1),
            (903, 70, 1, 0)):
        _insert(conn, 'work_order_equipments', {
            'id': row_id, 'work_order_id': 80, 'equipment_id': equipment_id,
            'is_primary': is_primary, 'sequence': sequence})
    _insert(conn, 'cases', {
        'id': 90, 'source_object_type': 'equipment',
        'source_object_id': '70'})
    _insert(conn, 'cases', {
        'id': 91, 'source_object_type': 'work_order',
        'source_object_id': '80'})
    _insert(conn, 'cases', {
        'id': 92, 'source_object_type': 'equipment',
        'source_object_id': 'abc'})
    _insert(conn, 'cases', {
        'id': 93, 'source_object_type': 'equipment',
        'source_object_id': '0'})
    _commit(conn)

    with tenant_scope(1):
        service = EquipmentWarrantyService(conn)
        assert service.equipment_exists(70) is True
        assert service.equipment_exists(999) is False
        assert service.equipment_exists('abc') is False
        briefs = service.equipment_briefs([70, 71, 999, 70])
        assert set(briefs.keys()) == {70, 71}
        assert briefs[70] == {
            'equipment_no': 'EQ-000070', 'name': '泵', 'org_id': 1}
        assert service.equipment_briefs([]) == {}

        assert service.work_order_equipment_ids(80) == [70, 71, 72, 73]
        assert service.work_order_equipment_ids(81) == []
        assert service.work_order_equipment_ids(999) is None

        assert service.case_equipment_ref(90) == {
            'applicable': True, 'equipment_id': 70}
        assert service.case_equipment_ref(91) == {
            'applicable': False, 'equipment_id': None}
        assert service.case_equipment_ref(92) == {
            'applicable': False, 'equipment_id': None}
        assert service.case_equipment_ref(93) == {
            'applicable': False, 'equipment_id': None}
        assert service.case_equipment_ref(999) is None

    # 缺表时实体辅助返回中性值
    empty = _conn()
    for table in ('equipment', 'work_orders', 'work_order_equipments',
                  'cases'):
        empty.execute('DROP TABLE %s' % table)
    empty.commit()
    with tenant_scope(1):
        service = EquipmentWarrantyService(empty)
        assert service.equipment_exists(1) is False
        assert service.equipment_briefs([1]) == {}
        assert service.work_order_equipment_ids(1) is None
        assert service.case_equipment_ref(1) is None


# --- P2 PG 兼容（批 57）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
