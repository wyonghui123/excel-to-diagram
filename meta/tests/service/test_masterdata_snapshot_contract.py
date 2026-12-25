# -*- coding: utf-8 -*-
"""[MTD P2-1 2026-12-23] 主数据只读快照契约测试。

覆盖：
  · 全部 snapshot_source 声明显式标注 invalidation；
  · 缺省策略唯一回落 snapshot_defaults（existing_objects / new_objects）；
  · on_write / read_through / ttl 三种失效策略分派；
  · drift 审计（快照列 vs 主数据实时值）与间接 via 的 unresolved 上报。
"""
from __future__ import annotations

import datetime as _dt
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta.services.masterdata_snapshot_service import (
    MasterdataSnapshotService,
    SnapshotContractError,
    SnapshotSpec,
    load_snapshot_specs,
    resolve_invalidation,
)
from meta.tests import test_db_support as _tds
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection

pytestmark = pytest.mark.unit


def _conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='mtd_snap_')), 'mem.db'))


@pytest.fixture(autouse=True)
def _fixture_tables_system_scope():
    """夹具临时表 snap_demo/parties/carriers 不在租户分类表内，PG 严格守卫下走系统作用域。"""
    from meta.core import db_backends as _db
    if _tds.current_backend() == _db.BACKEND_SQLITE:
        yield
        return
    from meta.core.tenant_context import system_scope
    with system_scope('test-masterdata-snapshot-fixture'):
        yield


@pytest.fixture
def ds():
    conn = _conn()
    conn.execute(
        'CREATE TABLE parties (id INTEGER PRIMARY KEY, tenant_id INTEGER, '
        'code TEXT, name TEXT)')
    conn.execute(
        'CREATE TABLE carriers (id INTEGER PRIMARY KEY, tenant_id INTEGER, '
        'party_id INTEGER, code TEXT, name TEXT, updated_at TEXT)')
    conn.execute(
        'CREATE TABLE snap_demo (id INTEGER PRIMARY KEY, tenant_id INTEGER, '
        'party_id INTEGER, label TEXT, updated_at TEXT)')
    data_source = MemDataSource(conn)
    try:
        yield data_source
    finally:
        conn.close()


def _seed(ds):
    ds.insert('parties', {
        'id': 10, 'tenant_id': 1, 'code': 'P-1', 'name': '主数据名'})
    ds.insert('carriers', {
        'id': 11, 'tenant_id': 1, 'party_id': 10, 'code': 'OLD-CODE',
        'name': 'OLD-NAME', 'updated_at': '2026-12-23 11:59:00'})
    return 10, 11


def _demo_spec(**overrides):
    base = dict(
        object_id='snap_demo', table='snap_demo', field_id='label',
        column='label', source_object='party', source_table='parties',
        source_field='name', source_column='name', via='party_id',
        invalidation='on_write', invalidation_source='declared',
        lookup_mode='relation', conditions=(('id', 'party_id'),))
    base.update(overrides)
    return SnapshotSpec(**base)


# ── 声明覆盖 ─────────────────────────────────────────────────────────
def test_every_snapshot_source_declares_invalidation():
    specs = load_snapshot_specs()
    assert specs
    assert all(s.declared_invalidation is not None for s in specs)
    assert all(s.invalidation_source == 'declared' for s in specs)
    assert all(s.invalidation == 'on_write' for s in specs)
    by_key = {(s.object_id, s.field_id): s for s in specs}
    assert by_key[('carrier', 'code')].lookup_mode == 'relation'
    assert by_key[('org_entity_version', 'manager_ref')].lookup_mode == 'composite'
    assert by_key[('version', 'product_code')].lookup_mode == 'self'
    assert by_key[('customer_account', 'name')].lookup_mode == 'unresolved'


# ── 缺省回落单点 ─────────────────────────────────────────────────────
def test_default_policy_fallback_uses_resolver_only():
    spec = SimpleNamespace(declared_invalidation=None, ttl_seconds=None)
    assert resolve_invalidation(spec, existing=True) == 'on_write'
    assert resolve_invalidation(spec, existing=False) == 'read_through'
    with pytest.raises(SnapshotContractError):
        resolve_invalidation(spec, config={})
    with pytest.raises(SnapshotContractError):
        resolve_invalidation(
            SimpleNamespace(declared_invalidation='bogus', ttl_seconds=None))
    with pytest.raises(SnapshotContractError):
        resolve_invalidation(
            SimpleNamespace(declared_invalidation='ttl', ttl_seconds=None))


# ── on_write：刷新 + drift 审计 ──────────────────────────────────────
def test_on_write_refresh_and_drift_audit(ds):
    _seed(ds)
    service = MasterdataSnapshotService(ds)
    report = service.audit_snapshots(object_id='carrier', tenant_id=1)
    assert report['drift'] == 2
    assert sorted(item['field'] for item in report['items']) == ['code', 'name']

    result = service.refresh_snapshot('carrier', 11, tenant_id=1)
    assert sorted(result['updated']) == ['code', 'name']
    row = ds.find_by_id('carriers', 11)
    assert row['code'] == 'P-1'
    assert row['name'] == '主数据名'

    again = service.refresh_snapshot('carrier', 11, tenant_id=1)
    assert again['updated'] == []
    assert all(f['status'] == 'fresh' for f in again['fields'])
    assert service.audit_snapshots(object_id='carrier', tenant_id=1)['drift'] == 0


# ── read_through：不落列 ────────────────────────────────────────────
def test_read_through_resolves_live_without_persisting(ds):
    _seed(ds)
    ds.insert('snap_demo', {
        'id': 20, 'tenant_id': 1, 'party_id': 10, 'label': 'STALE',
        'updated_at': '2026-12-23 12:00:00'})
    service = MasterdataSnapshotService(
        ds, specs=[_demo_spec(invalidation='read_through')])
    result = service.refresh_snapshot('snap_demo', 20, tenant_id=1)
    entry = result['fields'][0]
    assert entry['status'] == 'resolved'
    assert entry['value'] == '主数据名'
    assert entry['updated'] is False
    assert ds.find_by_id('snap_demo', 20)['label'] == 'STALE'
    report = service.audit_snapshots(object_id='snap_demo', tenant_id=1)
    assert report['checked'] == 1
    assert report['drift'] == 0


# ── ttl：过期才刷新 ──────────────────────────────────────────────────
def test_ttl_refreshes_only_after_expiry(ds):
    _seed(ds)
    ds.insert('snap_demo', {
        'id': 21, 'tenant_id': 1, 'party_id': 10, 'label': 'STALE',
        'updated_at': '2026-12-23 11:59:30'})
    service = MasterdataSnapshotService(
        ds, specs=[_demo_spec(invalidation='ttl', ttl_seconds=60)])
    fresh = service.refresh_snapshot(
        'snap_demo', 21, tenant_id=1, now=_dt.datetime(2026, 12, 23, 12, 0, 0))
    assert fresh['fields'][0]['status'] == 'fresh'
    assert ds.find_by_id('snap_demo', 21)['label'] == 'STALE'

    expired = service.refresh_snapshot(
        'snap_demo', 21, tenant_id=1, now=_dt.datetime(2026, 12, 23, 12, 2, 0))
    assert expired['fields'][0]['status'] == 'refreshed'
    assert ds.find_by_id('snap_demo', 21)['label'] == '主数据名'


# ── 间接 via：显式上报 unresolved，不误写 ───────────────────────────
def test_indirect_via_reported_unresolved():
    specs = [s for s in load_snapshot_specs()
             if s.object_id == 'customer_account']
    assert specs and all(s.lookup_mode == 'unresolved' for s in specs)
    conn = _conn()
    try:
        conn.execute(
            'CREATE TABLE customer_accounts (id INTEGER PRIMARY KEY, '
            'tenant_id INTEGER, relation_id INTEGER, name TEXT)')
        data_source = MemDataSource(conn)
        data_source.insert('customer_accounts', {
            'id': 1, 'tenant_id': 1, 'relation_id': 5, 'name': 'SNAP'})
        service = MasterdataSnapshotService(data_source, specs=specs)
        result = service.refresh_snapshot('customer_account', 1, tenant_id=1)
        assert result['fields'][0]['status'] == 'unresolved'
        assert result['updated'] == []
        report = service.audit_snapshots(object_id='customer_account', tenant_id=1)
        assert report['unresolved'] == 1
        assert report['drift'] == 0
    finally:
        conn.close()
