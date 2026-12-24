# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例以最小 DDL 建保修夹具表并写入夹具行。
"""P2-16 退役非阻断在保提示测试（UT-16 ~ UT-18）。"""

import pytest

from meta.core.coercion import today_str
from meta.services import asset_lifecycle_actions
from meta.services.asset_task_service import AssetTaskService
from meta.services.equipment_warranty_service import EquipmentWarrantyService
from meta.tests import test_db_support as _tds
from meta.tests.shared.work_execution_d_fixtures import (
    EQUIPMENT_ID,
    add_asset_task,
    build_d_series_db,
    new_ds,
)

@pytest.fixture(autouse=True)
def _fixture_tables_system_scope():
    """夹具表为最小 DDL（warranty_* 不在租户分类表内），PG 严格租户守卫下走系统作用域。"""
    from meta.tests import test_db_support as _tds
    from meta.core import db_backends as _db
    if _tds.current_backend() == _db.BACKEND_SQLITE:
        yield
        return
    from meta.core.tenant_context import system_scope
    with system_scope('test-asset-warranty-fixture'):
        yield


WARRANTY_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY,
    name VARCHAR(128),
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS warranty_contracts (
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
CREATE TABLE IF NOT EXISTS warranty_coverages (
    id INTEGER PRIMARY KEY,
    warranty_contract_id INTEGER,
    equipment_id INTEGER,
    start_date VARCHAR(32),
    end_date VARCHAR(32),
    status VARCHAR(16) DEFAULT 'ACTIVE',
    note VARCHAR(1000),
    tenant_id INTEGER DEFAULT 1
);
"""


def _add_warranty_ddl(conn):
    conn.executescript(WARRANTY_DDL)


def _seed_active_warranty(conn, equipment_id, *, contract_no='WC-2026-001'):
    conn.execute(
        'INSERT INTO warranty_contracts (id, org_id, contract_no, '
        'warranty_type, supplier_party_id, cover_parts, cover_labor, '
        'coverage_scope, status) VALUES '
        "(1, 1, ?, 'EXTENDED', NULL, 1, 1, '整机', 'ACTIVE')",
        [contract_no])
    conn.execute(
        'INSERT INTO warranty_coverages (id, warranty_contract_id, '
        'equipment_id, start_date, end_date, status, note) VALUES '
        "(1, 1, ?, ?, '2099-12-31', 'ACTIVE', NULL)",
        [equipment_id, today_str()])
    conn.commit()


def _warranty_only_conn():
    conn = _tds.new_compat_conn()
    _add_warranty_ddl(conn)
    conn.commit()
    return conn


class _DummyLifecycleService:
    def __init__(self, ds, retire_result):
        self.ds = ds
        self._retire_result = retire_result

    def retire(self, equipment_id, **kwargs):
        result = dict(self._retire_result)
        result.setdefault('equipment_id', equipment_id)
        return result


# ------------------------------------------------------------------ UT-16
def test_ut16_retire_handler_appends_warning_when_in_warranty(monkeypatch):
    conn = _warranty_only_conn()
    _seed_active_warranty(conn, 10)
    service = _DummyLifecycleService(conn, {
        'idempotent': False, 'lifecycle_status': 'RETIRED'})
    monkeypatch.setattr(asset_lifecycle_actions, '_service', lambda: service)

    result = asset_lifecycle_actions.retire_handler({'equipment_id': 10})
    assert result['success'] is True
    data = result['data']
    assert data['idempotent'] is False
    assert data['warnings'][0]['code'] == 'EQUIPMENT_IN_WARRANTY'
    assert data['warnings'][0]['contract_no'] == 'WC-2026-001'
    assert '设备退役完成' in result['message']
    assert '设备仍在保：' in result['message']
    assert 'WC-2026-001' in result['message']
    assert '2099-12-31' in result['message']


def test_ut16_retire_handler_without_warranty_keeps_shape(monkeypatch):
    conn = _warranty_only_conn()
    service = _DummyLifecycleService(conn, {
        'idempotent': False, 'lifecycle_status': 'RETIRED'})
    monkeypatch.setattr(asset_lifecycle_actions, '_service', lambda: service)

    result = asset_lifecycle_actions.retire_handler({'equipment_id': 11})
    assert result['success'] is True
    assert 'warnings' not in result['data']
    assert result['message'] == '设备退役完成'


def test_ut16_retire_handler_idempotent_also_reports_warning(monkeypatch):
    conn = _warranty_only_conn()
    _seed_active_warranty(conn, 10)
    service = _DummyLifecycleService(conn, {
        'idempotent': True, 'lifecycle_status': 'RETIRED'})
    monkeypatch.setattr(asset_lifecycle_actions, '_service', lambda: service)

    result = asset_lifecycle_actions.retire_handler({'equipment_id': 10})
    assert result['success'] is True
    assert result['data']['warnings'][0]['code'] == 'EQUIPMENT_IN_WARRANTY'
    assert result['message'].startswith('设备已处于退役状态（幂等命中）')
    assert '设备仍在保：' in result['message']


# ------------------------------------------------------------------ UT-17
def _prepare_asset_db(retire_task_id='t-retire-0001'):
    conn = build_d_series_db()
    _add_warranty_ddl(conn)
    add_asset_task(conn, task_id=retire_task_id, action='retire',
                   equipment_id=EQUIPMENT_ID)
    conn.commit()
    return conn


def test_ut17_asset_task_retire_confirm_includes_warnings():
    conn = _prepare_asset_db()
    _seed_active_warranty(conn, EQUIPMENT_ID)
    ds = new_ds(conn)

    result = AssetTaskService(ds).confirm(
        't-retire-0001', {'client_token': 'retire-1'}, 'tester')
    assert result['task_status'] == 'done'
    assert result['asset_action'] == 'retire'
    assert result['inventory_transactions'] == 0
    assert result['warnings'][0]['code'] == 'EQUIPMENT_IN_WARRANTY'
    assert result['warnings'][0]['message'].startswith('设备仍在保：')


def test_ut17_asset_task_idempotent_retire_reports_warnings():
    conn = _prepare_asset_db('t-retire-0002')
    _seed_active_warranty(conn, EQUIPMENT_ID)
    conn.execute(
        'INSERT INTO task_events (id, task_id, event_type, from_status, '
        'to_status, actor, payload, doc_ref, occurred_at, created_at) '
        "VALUES ('evt-retire-idem-1', 't-retire-0002', 'asset_confirm', "
        "'ready', 'done', 'tester', '{}', 'retire-idem', "
        "datetime('now'), datetime('now'))")
    conn.commit()
    ds = new_ds(conn)

    result = AssetTaskService(ds).confirm(
        't-retire-0002', {'client_token': 'retire-idem'}, 'tester')
    assert result['task_status'] == 'done'
    assert result['warnings'][0]['code'] == 'EQUIPMENT_IN_WARRANTY'
    lifecycle = conn.execute(
        'SELECT lifecycle_status FROM equipment WHERE id = ?',
        [EQUIPMENT_ID]).fetchone()[0]
    assert lifecycle == 'IN_SERVICE'


def test_ut17_non_retire_or_no_warranty_has_no_warnings():
    conn = _prepare_asset_db('t-retire-0003')
    ds = new_ds(conn)
    result = AssetTaskService(ds).confirm(
        't-retire-0003', {'client_token': 'retire-3'}, 'tester')
    assert result['task_status'] == 'done'
    assert 'warnings' not in result

    conn2 = build_d_series_db()
    _add_warranty_ddl(conn2)
    add_asset_task(conn2, task_id='t-move-0001', action='move',
                   equipment_id=EQUIPMENT_ID)
    _seed_active_warranty(conn2, EQUIPMENT_ID)
    conn2.commit()
    result2 = AssetTaskService(new_ds(conn2)).confirm(
        't-move-0001', {'client_token': 'move-1'}, 'tester')
    assert result2['task_status'] == 'done'
    assert 'warnings' not in result2


# ------------------------------------------------------------- UT-16 / UT-17
def test_ut16_ut17_warranty_lookup_failure_never_blocks(monkeypatch):
    def boom(self, equipment_id, on_date=None):
        raise RuntimeError('warranty lookup failed')

    monkeypatch.setattr(EquipmentWarrantyService, 'find_active_coverage', boom)

    conn = _warranty_only_conn()
    service = _DummyLifecycleService(conn, {
        'idempotent': False, 'lifecycle_status': 'RETIRED'})
    monkeypatch.setattr(asset_lifecycle_actions, '_service', lambda: service)
    handler_result = asset_lifecycle_actions.retire_handler(
        {'equipment_id': 10})
    assert handler_result['success'] is True
    assert 'warnings' not in handler_result['data']
    assert handler_result['message'] == '设备退役完成'

    task_conn = _prepare_asset_db('t-retire-0004')
    task_result = AssetTaskService(new_ds(task_conn)).confirm(
        't-retire-0004', {'client_token': 'retire-4'}, 'tester')
    assert task_result['task_status'] == 'done'
    assert 'warnings' not in task_result
    lifecycle = task_conn.execute(
        'SELECT lifecycle_status FROM equipment WHERE id = ?',
        [EQUIPMENT_ID]).fetchone()[0]
    assert lifecycle == 'RETIRED'


# ------------------------------------------------------------------ UT-18
def test_ut18_retire_paths_keep_sla_and_work_order_facts_unchanged(monkeypatch):
    conn = _prepare_asset_db('t-retire-0005')
    _seed_active_warranty(conn, EQUIPMENT_ID)
    conn.executescript(
        'CREATE TABLE IF NOT EXISTS work_order_cost_snapshot ('
        'id INTEGER PRIMARY KEY, work_order_id INTEGER, '
        'total_cost NUMERIC(18, 2) DEFAULT 0, tenant_id INTEGER DEFAULT 1);'
        'CREATE TABLE IF NOT EXISTS sla_coverages ('
        'id INTEGER PRIMARY KEY, code VARCHAR(64), '
        'tenant_id INTEGER DEFAULT 1);')
    columns = [row[1] for row in conn.execute('PRAGMA table_info(work_orders)')]
    if 'coverage_id' not in columns:
        conn.execute('ALTER TABLE work_orders ADD COLUMN coverage_id INTEGER')
    work_order_id = conn.execute(
        'SELECT id FROM work_orders LIMIT 1').fetchone()[0]
    conn.execute('UPDATE work_orders SET coverage_id = ? WHERE id = ?',
                 [77, work_order_id])
    conn.execute(
        'INSERT INTO work_order_cost_snapshot (id, work_order_id, total_cost) '
        'VALUES (1, ?, 123.45)', [work_order_id])
    conn.execute(
        "INSERT INTO sla_coverages (id, code) VALUES (1, 'SLA-OLD')")
    conn.commit()

    def snapshot():
        return {
            'work_orders': conn.execute(
                'SELECT id, coverage_id FROM work_orders ORDER BY id '
            ).fetchall(),
            'cost': conn.execute(
                'SELECT * FROM work_order_cost_snapshot ORDER BY id '
            ).fetchall(),
            'sla': conn.execute(
                'SELECT * FROM sla_coverages ORDER BY id').fetchall(),
            'contracts': conn.execute(
                'SELECT * FROM warranty_contracts ORDER BY id').fetchall(),
            'coverages': conn.execute(
                'SELECT * FROM warranty_coverages ORDER BY id').fetchall(),
        }

    before = snapshot()
    result = AssetTaskService(new_ds(conn)).confirm(
        't-retire-0005', {'client_token': 'retire-5'}, 'tester')
    assert result['warnings'][0]['code'] == 'EQUIPMENT_IN_WARRANTY'

    dummy = _DummyLifecycleService(conn, {
        'idempotent': False, 'lifecycle_status': 'RETIRED'})
    monkeypatch.setattr(asset_lifecycle_actions, '_service', lambda: dummy)
    handler_result = asset_lifecycle_actions.retire_handler(
        {'equipment_id': EQUIPMENT_ID})
    assert handler_result['success'] is True

    assert snapshot() == before
    row = conn.execute(
        'SELECT coverage_id FROM work_orders WHERE id = ?',
        [work_order_id]).fetchone()
    assert row[0] == 77
