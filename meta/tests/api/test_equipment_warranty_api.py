# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例以最小 DDL 建保修/设备夹具表并写入夹具行。
"""P2-16 设备在保只读 API 测试（UT-10 ~ UT-15）。"""

import pytest
from flask import Flask

from meta.api import equipment_warranty_api as api_mod
from meta.services import auth_middleware as auth_mw
from meta.tests import test_db_support as _tds

LEGACY_TABLES_DDL = """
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
    coverage_id INTEGER,
    status VARCHAR(32) DEFAULT 'OPEN',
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
CREATE TABLE work_order_cost_snapshot (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER,
    total_cost NUMERIC(18, 2) DEFAULT 0,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE sla_coverages (
    id INTEGER PRIMARY KEY,
    code VARCHAR(64),
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE cases (
    id INTEGER PRIMARY KEY,
    source_object_type VARCHAR(64),
    source_object_id VARCHAR(64),
    tenant_id INTEGER DEFAULT 1
);
"""


class _FakeBlacklist:
    def is_blacklisted(self, token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester'}


def _conn():
    conn = _tds.new_compat_conn()
    conn.executescript(LEGACY_TABLES_DDL)
    conn.commit()
    return conn


def _insert(conn, table, data):
    cols = ', '.join(data.keys())
    marks = ', '.join('?' for _ in data)
    conn.execute(
        'INSERT INTO {0} ({1}) VALUES ({2})'.format(table, cols, marks),
        list(data.values()))


def _equipment(conn, equipment_id, *, org_id=1):
    _insert(conn, 'equipment', {
        'id': equipment_id, 'equipment_no': 'EQ-%06d' % equipment_id,
        'name': '设备%s' % equipment_id, 'org_id': org_id, 'tenant_id': 1})


def _contract(conn, contract_id, *, no=None, warranty_type='EXTENDED',
              supplier_party_id=None, cover_parts=1, cover_labor=1,
              org_id=1, status='ACTIVE'):
    _insert(conn, 'warranty_contracts', {
        'id': contract_id, 'org_id': org_id,
        'contract_no': no or 'WC-%04d' % contract_id,
        'warranty_type': warranty_type,
        'supplier_party_id': supplier_party_id,
        'cover_parts': cover_parts, 'cover_labor': cover_labor,
        'coverage_scope': '整机', 'status': status, 'tenant_id': 1})


def _coverage(conn, coverage_id, contract_id, equipment_id, *,
              start='2026-01-01', end='2027-01-01', status='ACTIVE'):
    _insert(conn, 'warranty_coverages', {
        'id': coverage_id, 'warranty_contract_id': contract_id,
        'equipment_id': equipment_id, 'start_date': start, 'end_date': end,
        'status': status, 'note': None, 'tenant_id': 1})


def _commit(conn):
    conn.commit()


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    permitted = set()
    monkeypatch.setattr(
        auth_mw, 'evaluate_code', lambda user, code: code in permitted)

    def build(conn, allowed=(
            'equipment:read', 'work_order:read', 'case:read')):
        permitted.clear()
        permitted.update(allowed)
        api_mod.init_equipment_warranty_ds(conn)
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_blueprint(api_mod.equipment_warranty_bp)
        return app.test_client()

    yield build
    api_mod._ds = None


def _seed_basic(conn):
    _equipment(conn, 10)
    _equipment(conn, 11)
    _insert(conn, 'parties', {'id': 5, 'name': 'XX 维保', 'tenant_id': 1})
    _contract(conn, 1, no='WC-2026-001', warranty_type='EXTENDED',
              supplier_party_id=5)
    _coverage(conn, 100, 1, 10)
    _commit(conn)


# ------------------------------------------------------------------ UT-10
def test_ut10_single_equipment_coverage(api):
    conn = _conn()
    _seed_basic(conn)
    client = api(conn)

    resp = client.get(
        '/api/v2/equipment-warranty/coverage'
        '?equipment_id=10&on_date=2026-12-20')
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['success'] is True
    data = body['data']
    assert data['equipment_id'] == 10
    assert data['on_date'] == '2026-12-20'
    assert data['covered'] is True
    assert data['hit']['contract']['id'] == 1
    assert data['hit']['coverage']['id'] == 100
    assert data['text'].startswith('设备仍在保：')
    assert 'WC-2026-001' in data['text']
    assert '至 2027-01-01' in data['text']

    uncovered = client.get(
        '/api/v2/equipment-warranty/coverage'
        '?equipment_id=11&on_date=2026-12-20').get_json()
    assert uncovered['success'] is True
    assert uncovered['data']['covered'] is False
    assert uncovered['data']['hit'] is None
    assert uncovered['data']['text'] is None

    missing = client.get(
        '/api/v2/equipment-warranty/coverage'
        '?equipment_id=999&on_date=2026-12-20')
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'EQUIPMENT_NOT_FOUND'

    for query in ('', '?equipment_id=abc', '?equipment_id=0',
                  '?equipment_id=-1'):
        bad = client.get('/api/v2/equipment-warranty/coverage' + query)
        assert bad.status_code == 400, query
        assert bad.get_json()['code'] == 'INVALID_ARGUMENT'

    bad_date = client.get(
        '/api/v2/equipment-warranty/coverage'
        '?equipment_id=10&on_date=2026/12/20')
    assert bad_date.status_code == 400
    assert bad_date.get_json()['code'] == 'INVALID_ARGUMENT'
    assert 'YYYY-MM-DD' in bad_date.get_json()['message']

    # 无 equipment:read → 403
    client_denied = api(conn, allowed=('work_order:read',))
    denied = client_denied.get(
        '/api/v2/equipment-warranty/coverage?equipment_id=10')
    assert denied.status_code == 403


# ------------------------------------------------------------------ UT-11
def test_ut11_batch_coverages(api):
    conn = _conn()
    _seed_basic(conn)
    _equipment(conn, 12)
    client = api(conn)

    resp = client.get(
        '/api/v2/equipment-warranty/coverages'
        '?equipment_ids=10,11,999,10&on_date=2026-12-20')
    body = resp.get_json()
    assert resp.status_code == 200, body
    items = body['data']['items']
    assert body['data']['on_date'] == '2026-12-20'
    assert [item['equipment_id'] for item in items] == [10, 11, 999]
    assert [item['covered'] for item in items] == [True, False, False]
    assert items[0]['text'].startswith('设备仍在保：')

    for query in ('', '?equipment_ids=', '?equipment_ids=10,abc',
                  '?equipment_ids=0'):
        bad = client.get('/api/v2/equipment-warranty/coverages' + query)
        assert bad.status_code == 400, query
        assert bad.get_json()['code'] == 'INVALID_ARGUMENT'

    too_many = ','.join(str(index) for index in range(1, 202))
    over = client.get(
        '/api/v2/equipment-warranty/coverages?equipment_ids=' + too_many)
    assert over.status_code == 400
    assert over.get_json()['code'] == 'INVALID_ARGUMENT'

    bad_date = client.get(
        '/api/v2/equipment-warranty/coverages'
        '?equipment_ids=10&on_date=bad-date')
    assert bad_date.status_code == 400


# ------------------------------------------------------------------ UT-12
def test_ut12_work_order_hints(api):
    conn = _conn()
    _seed_basic(conn)
    for equipment_id in (12, 13):
        _equipment(conn, equipment_id)
    _contract(conn, 2, warranty_type='MANUFACTURER')
    _coverage(conn, 200, 2, 12)
    _contract(conn, 3, warranty_type='EXTENDED')
    _coverage(conn, 300, 3, 13)
    _insert(conn, 'work_orders', {
        'id': 7, 'equipment_id': 10, 'coverage_id': None,
        'status': 'OPEN', 'tenant_id': 1})
    for row_id, equipment_id, is_primary, sequence in (
            (700, 11, 1, 2),
            (701, 12, 1, 1),
            (702, 10, 1, 0),
            (703, 13, 0, 1)):
        _insert(conn, 'work_order_equipments', {
            'id': row_id, 'work_order_id': 7, 'equipment_id': equipment_id,
            'is_primary': is_primary, 'sequence': sequence, 'tenant_id': 1})
    _insert(conn, 'work_orders', {
        'id': 8, 'equipment_id': None, 'coverage_id': None,
        'status': 'OPEN', 'tenant_id': 1})
    _commit(conn)
    client = api(conn)

    resp = client.get(
        '/api/v2/equipment-warranty/work-orders/7/hints'
        '?on_date=2026-12-20')
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body['data']['work_order_id'] == 7
    hints = body['data']['hints']
    assert [item['equipment_id'] for item in hints] == [10, 12, 11, 13]
    assert [item['covered'] for item in hints] == [True, True, False, True]
    assert hints[0]['equipment_no'] == 'EQ-000010'
    assert hints[0]['equipment_name'] == '设备10'
    assert hints[0]['text'].startswith('设备仍在保：')
    assert hints[2]['hit'] is None and hints[2]['text'] is None

    empty = client.get(
        '/api/v2/equipment-warranty/work-orders/8/hints'
        '?on_date=2026-12-20').get_json()
    assert empty['success'] is True
    assert empty['data']['hints'] == []

    missing = client.get(
        '/api/v2/equipment-warranty/work-orders/999/hints')
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'WORK_ORDER_NOT_FOUND'

    bad = client.get('/api/v2/equipment-warranty/work-orders/7/hints?on_date=x')
    assert bad.status_code == 400

    client_denied = api(conn, allowed=('equipment:read',))
    assert client_denied.get(
        '/api/v2/equipment-warranty/work-orders/7/hints').status_code == 403


# ------------------------------------------------------------------ UT-13
def test_ut13_case_hint(api):
    conn = _conn()
    _seed_basic(conn)
    _insert(conn, 'cases', {
        'id': 12, 'source_object_type': 'equipment',
        'source_object_id': '10', 'tenant_id': 1})
    _insert(conn, 'cases', {
        'id': 13, 'source_object_type': 'equipment',
        'source_object_id': '11', 'tenant_id': 1})
    _insert(conn, 'cases', {
        'id': 14, 'source_object_type': 'work_order',
        'source_object_id': '7', 'tenant_id': 1})
    _insert(conn, 'cases', {
        'id': 15, 'source_object_type': 'equipment',
        'source_object_id': 'abc', 'tenant_id': 1})
    _insert(conn, 'cases', {
        'id': 16, 'source_object_type': 'equipment',
        'source_object_id': '999', 'tenant_id': 1})
    _commit(conn)
    client = api(conn)

    hit = client.get(
        '/api/v2/equipment-warranty/cases/12/hint?on_date=2026-12-20')
    body = hit.get_json()
    assert hit.status_code == 200, body
    data = body['data']
    assert data['applicable'] is True
    assert data['equipment_id'] == 10
    assert data['equipment_no'] == 'EQ-000010'
    assert data['equipment_name'] == '设备10'
    assert data['covered'] is True
    assert data['hit']['contract']['id'] == 1
    assert data['text'].startswith('设备仍在保：')

    uncovered = client.get(
        '/api/v2/equipment-warranty/cases/13/hint?on_date=2026-12-20'
    ).get_json()['data']
    assert uncovered['applicable'] is True
    assert uncovered['covered'] is False
    assert uncovered['hit'] is None and uncovered['text'] is None

    non_equipment = client.get(
        '/api/v2/equipment-warranty/cases/14/hint?on_date=2026-12-20'
    ).get_json()['data']
    assert non_equipment['applicable'] is False
    assert non_equipment['equipment_id'] is None
    assert non_equipment['covered'] is False

    bad_source = client.get(
        '/api/v2/equipment-warranty/cases/15/hint?on_date=2026-12-20'
    ).get_json()['data']
    assert bad_source['applicable'] is False

    missing_equipment = client.get(
        '/api/v2/equipment-warranty/cases/16/hint?on_date=2026-12-20'
    )
    assert missing_equipment.status_code == 200
    absent = missing_equipment.get_json()['data']
    assert absent['applicable'] is True
    assert absent['equipment_id'] == 999
    assert absent['equipment_no'] is None
    assert absent['covered'] is False
    assert absent['hit'] is None

    missing_case = client.get('/api/v2/equipment-warranty/cases/999/hint')
    assert missing_case.status_code == 404
    assert missing_case.get_json()['code'] == 'CASE_NOT_FOUND'

    bad = client.get('/api/v2/equipment-warranty/cases/12/hint?on_date=x')
    assert bad.status_code == 400

    client_denied = api(conn, allowed=('equipment:read',))
    assert client_denied.get(
        '/api/v2/equipment-warranty/cases/12/hint').status_code == 403


# ------------------------------------------------------------------ UT-14
def test_ut14_summary_and_parameter_errors(api):
    conn = _conn()
    _equipment(conn, 10, org_id=1)
    _equipment(conn, 11, org_id=1)
    _equipment(conn, 20, org_id=2)
    _insert(conn, 'parties', {'id': 5, 'name': 'XX 维保', 'tenant_id': 1})
    _contract(conn, 1, no='WC-1', warranty_type='EXTENDED',
              supplier_party_id=5, org_id=1)
    _contract(conn, 2, warranty_type='SUPPLIER', supplier_party_id=5,
              org_id=2)
    _coverage(conn, 100, 1, 10, end='2027-01-10')
    _coverage(conn, 101, 1, 11, end='2026-12-20')
    _coverage(conn, 200, 2, 20, end='2027-01-05')
    _commit(conn)
    client = api(conn)

    resp = client.get(
        '/api/v2/equipment-warranty/summary?on_date=2026-12-20')
    body = resp.get_json()
    assert resp.status_code == 200, body
    data = body['data']
    assert data['expiring_days'] == 30
    assert data['active_equipment_count'] == 3
    assert data['active_coverage_count'] == 3
    assert data['expiring_count'] == 3
    assert data['by_warranty_type'] == [
        {'warranty_type': 'EXTENDED', 'count': 2},
        {'warranty_type': 'SUPPLIER', 'count': 1},
    ]

    by_org = client.get(
        '/api/v2/equipment-warranty/summary'
        '?org_id=1&on_date=2026-12-20&expiring_days=30').get_json()['data']
    assert by_org['org_id'] == 1
    assert by_org['active_equipment_count'] == 2
    assert by_org['active_coverage_count'] == 2
    assert by_org['expiring_count'] == 2

    for query in ('?org_id=abc', '?org_id=0', '?expiring_days=366',
                  '?expiring_days=-1', '?expiring_days=abc',
                  '?on_date=2026/12/20'):
        bad = client.get('/api/v2/equipment-warranty/summary' + query)
        assert bad.status_code == 400, query
        assert bad.get_json()['code'] == 'INVALID_ARGUMENT'

    client_denied = api(conn, allowed=('case:read',))
    assert client_denied.get(
        '/api/v2/equipment-warranty/summary').status_code == 403


# ------------------------------------------------------------------ UT-15
def test_ut15_all_endpoints_are_read_only(api):
    conn = _conn()
    _seed_basic(conn)
    _insert(conn, 'work_orders', {
        'id': 7, 'equipment_id': 10, 'coverage_id': None,
        'status': 'OPEN', 'tenant_id': 1})
    _insert(conn, 'work_order_equipments', {
        'id': 700, 'work_order_id': 7, 'equipment_id': 10,
        'is_primary': 1, 'sequence': 1, 'tenant_id': 1})
    _insert(conn, 'work_order_cost_snapshot', {
        'id': 1, 'work_order_id': 7, 'total_cost': 100, 'tenant_id': 1})
    _insert(conn, 'sla_coverages', {
        'id': 1, 'code': 'SLA-1', 'tenant_id': 1})
    _insert(conn, 'cases', {
        'id': 12, 'source_object_type': 'equipment',
        'source_object_id': '10', 'tenant_id': 1})
    _commit(conn)

    def snapshot():
        tables = ('equipment', 'parties', 'warranty_contracts',
                  'warranty_coverages', 'work_orders',
                  'work_order_equipments', 'work_order_cost_snapshot',
                  'sla_coverages', 'cases')
        return {
            table: conn.execute(
                'SELECT * FROM {0} ORDER BY id'.format(table)).fetchall()
            for table in tables
        }

    before = snapshot()
    client = api(conn)
    for url in (
            '/api/v2/equipment-warranty/coverage?equipment_id=10'
            '&on_date=2026-12-20',
            '/api/v2/equipment-warranty/coverages?equipment_ids=10,11'
            '&on_date=2026-12-20',
            '/api/v2/equipment-warranty/work-orders/7/hints'
            '?on_date=2026-12-20',
            '/api/v2/equipment-warranty/cases/12/hint?on_date=2026-12-20',
            '/api/v2/equipment-warranty/summary?on_date=2026-12-20'):
        resp = client.get(url)
        assert resp.status_code == 200, (url, resp.get_json())
    assert snapshot() == before


def test_api_degrades_to_200_when_warranty_tables_missing(api):
    """未迁移库（缺保修表）按 §2.7/§3.3 降级为空统计/无在保，不返回 500。"""
    conn = _conn()
    _seed_basic(conn)
    _insert(conn, 'work_orders', {
        'id': 7, 'equipment_id': 10, 'coverage_id': None,
        'status': 'OPEN', 'tenant_id': 1})
    _insert(conn, 'cases', {
        'id': 12, 'source_object_type': 'equipment',
        'source_object_id': '10', 'tenant_id': 1})
    conn.commit()
    conn.execute('DROP TABLE warranty_coverages')
    conn.execute('DROP TABLE warranty_contracts')
    conn.commit()
    client = api(conn)

    single = client.get(
        '/api/v2/equipment-warranty/coverage'
        '?equipment_id=10&on_date=2026-12-20')
    assert single.status_code == 200
    assert single.get_json()['data']['covered'] is False

    batch = client.get(
        '/api/v2/equipment-warranty/coverages'
        '?equipment_ids=10,11&on_date=2026-12-20')
    assert batch.status_code == 200
    assert [item['covered'] for item in batch.get_json()['data']['items']] == [
        False, False]

    hints = client.get(
        '/api/v2/equipment-warranty/work-orders/7/hints'
        '?on_date=2026-12-20')
    assert hints.status_code == 200
    assert hints.get_json()['data']['hints'][0]['covered'] is False

    case_hint = client.get(
        '/api/v2/equipment-warranty/cases/12/hint?on_date=2026-12-20')
    assert case_hint.status_code == 200
    assert case_hint.get_json()['data']['covered'] is False

    summary = client.get(
        '/api/v2/equipment-warranty/summary?on_date=2026-12-20')
    assert summary.status_code == 200
    data = summary.get_json()['data']
    assert data['active_equipment_count'] == 0
    assert data['active_coverage_count'] == 0
    assert data['expiring'] == []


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
