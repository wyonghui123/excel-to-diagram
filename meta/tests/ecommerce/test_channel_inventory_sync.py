# ALLOW_RAW_SQL: 渠道库存同步测试在内存库补建 ATP 依赖表并直查余额/任务副作用
# -*- coding: utf-8 -*-
"""B2C 电商 P1-T2 · 渠道库存同步（共享 ATP/阈值/防抖/死信/不建第二本库存）。"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from meta.migrations.v586__omni_policy_metadata import (
    migrate_conn as migrate_v586,
)
from meta.services.channel_common import OmniError
from meta.services.channel_inventory_sync_service import (
    ChannelInventorySyncService,
)
from meta.services.omni_profile_service import OmniProfileService
from meta.tests.ecommerce.ecommerce_fixtures import (
    ITEM_ID, LOCATION_ID, ORG_ID, add_listing, build_ecom_ds,
)

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'

ATP_AUX_DDL = """
CREATE TABLE IF NOT EXISTS inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER, item_id INTEGER,
    location_id INTEGER, batch_id INTEGER, stock_status TEXT,
    qty_on_hand REAL, qty_reserved REAL, stock_segment_type TEXT,
    updated_at TEXT, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, reservation_no TEXT,
    org_id INTEGER, item_id INTEGER, location_id INTEGER, batch_id INTEGER,
    uom_id INTEGER, demand_object_type TEXT, demand_object_id INTEGER,
    peg_type TEXT, qty_reserved REAL DEFAULT 0, qty_fulfilled REAL DEFAULT 0,
    status TEXT DEFAULT 'open', valid_from DATETIME, valid_to DATETIME,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_locks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, lock_code_id INTEGER,
    org_id INTEGER DEFAULT 1, item_id INTEGER, location_id INTEGER,
    qty REAL, reason VARCHAR(200), status VARCHAR(20) DEFAULT 'active',
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_allocation_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT, channel VARCHAR(20) NOT NULL,
    scope_level VARCHAR(20) NOT NULL DEFAULT 'channel', scope_id INTEGER,
    location_group_id INTEGER, cap_qty REAL,
    used_qty REAL NOT NULL DEFAULT 0, priority INTEGER NOT NULL DEFAULT 100,
    valid_from DATETIME NOT NULL DEFAULT '2020-01-01 00:00:00',
    valid_to DATETIME, created_at DATETIME, updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_quota_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id INTEGER NOT NULL,
    schedule_id INTEGER, seq INTEGER NOT NULL DEFAULT 1, qty REAL NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'active', expires_at DATETIME,
    created_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


PRICING_DDL = """
CREATE TABLE IF NOT EXISTS rate_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, name TEXT NOT NULL,
    type TEXT, currency TEXT NOT NULL DEFAULT 'CNY', owner_org_id INTEGER,
    party_id INTEGER, status TEXT NOT NULL DEFAULT 'draft', description TEXT,
    created_at TEXT, updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rate_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL, name TEXT NOT NULL,
    rate_class TEXT NOT NULL DEFAULT 'price', calc_type TEXT DEFAULT 'fixed',
    rate_source TEXT DEFAULT 'rate_record', sign TEXT DEFAULT '+',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS rate_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL,
    rate_table_id INTEGER NOT NULL, key_schema_id INTEGER NOT NULL DEFAULT 0,
    keys TEXT NOT NULL, rate_type_id INTEGER NOT NULL DEFAULT 1,
    rate REAL, value REAL, valid_from DATETIME, valid_to DATETIME,
    currency TEXT, rate_unit TEXT, rate_qty REAL,
    priority INTEGER NOT NULL DEFAULT 100,
    status TEXT NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _seed_internal_price(conn, rate, item_id=ITEM_ID, *,
                         valid_from=None, valid_to=None):
    table = conn.execute(
        "SELECT id FROM rate_tables WHERE code = 'CH-STD'").fetchone()
    if table is None:
        cur = conn.execute(
            "INSERT INTO rate_tables (code, name, currency, status, tenant_id) "
            "VALUES ('CH-STD', '渠道取价表', 'CNY', 'approved', 1)")
        table_id = cur.lastrowid
    else:
        table_id = table['id']
    rate_type = conn.execute(
        "SELECT id FROM rate_types WHERE code = 'PRICE'").fetchone()
    if rate_type is None:
        cur = conn.execute(
            "INSERT INTO rate_types (code, name, rate_class, tenant_id) "
            "VALUES ('PRICE', '标准价', 'price', 1)")
        rate_type_id = cur.lastrowid
    else:
        rate_type_id = rate_type['id']
    seq = conn.execute(
        'SELECT COALESCE(MAX(id), 0) + 1 FROM rate_records').fetchone()[0]
    conn.execute(
        'INSERT INTO rate_records (code, rate_table_id, key_schema_id, keys, '
        'rate_type_id, rate, rate_qty, valid_from, valid_to, priority, '
        "status, tenant_id) VALUES (?, ?, 0, ?, ?, ?, 1, ?, ?, 100, "
        "'active', 1)",
        ['RR-%s' % seq, table_id, json.dumps({'item_id': item_id}),
         rate_type_id, rate, valid_from, valid_to])
    conn.commit()


class _FakeAdapter:
    channel_code = 'taobao'

    def __init__(self, response=None, error=None):
        self.calls = []
        self.response = response or {'accepted': 1, 'failed': 0}
        self.error = error

    def push_inventory(self, config, items):
        self.calls.append((config, items))
        if self.error:
            raise self.error
        response = self.response() if callable(self.response) \
            else self.response
        return dict(response)


def _setup(qty_on_hand: float = 10.0, dead_letter_threshold: int = 3):
    conn, ds, shop_id = build_ecom_ds(
        shop_active=True, dead_letter_threshold=dead_letter_threshold)
    with redirect_stdout(io.StringIO()):
        migrate_v586(conn)
    conn.executescript(ATP_AUX_DDL)
    conn.executescript(PRICING_DDL)
    OmniProfileService(ds).create_profile({
        'org_id': ORG_ID, 'location_id': LOCATION_ID,
        'ownership_type': 'direct', 'share_policy': 'shared',
        'is_ship_from_store_enabled': True, 'is_bopis_enabled': True,
        'effective_from': '2026-01-01 00:00:00',
    }, actor='tester')
    conn.execute(
        "INSERT INTO inventory_balances (org_id, item_id, location_id, "
        "stock_status, qty_on_hand, qty_reserved, stock_segment_type, "
        "tenant_id) VALUES (?, ?, ?, 'unrestricted', ?, 0, 'owned', 1)",
        [ORG_ID, ITEM_ID, LOCATION_ID, qty_on_hand])
    conn.commit()
    return conn, ds, shop_id


def test_compute_report_uses_atp_override_buffer_and_threshold():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    listing_id = add_listing(
        ds, shop_id, safety_stock_buffer=2, off_shelf_threshold=9)
    service = ChannelInventorySyncService(ds)
    report = service.compute_report(listing_id, moment=MOMENT)
    assert report['platform_report_qty'] == 8
    assert report['atp_report_channel'] == 10
    assert report['off_shelf'] is True
    ok_listing = add_listing(
        ds, shop_id, external_sku_id='TB-SKU-2', item_id=ITEM_ID + 1,
        safety_stock_buffer=1, off_shelf_threshold=8)
    conn.execute(
        "INSERT INTO inventory_balances (org_id, item_id, location_id, "
        "stock_status, qty_on_hand, qty_reserved, stock_segment_type, "
        "tenant_id) VALUES (?, ?, ?, 'unrestricted', 10, 0, 'owned', 1)",
        [ORG_ID, ITEM_ID + 1, LOCATION_ID])
    conn.commit()
    report2 = service.compute_report(ok_listing, moment=MOMENT)
    assert report2['platform_report_qty'] == 9
    assert report2['off_shelf'] is False


def test_off_shelf_creates_task_and_recovers_after_restock():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    listing_id = add_listing(
        ds, shop_id, safety_stock_buffer=2, off_shelf_threshold=9)
    service = ChannelInventorySyncService(ds)
    fake = _FakeAdapter()
    first = service.sync_listing(
        listing_id, moment=MOMENT, actor='tester', adapter=fake)
    assert first['status'] == 'off_shelf' and first['off_shelf'] is True
    assert first['task_id']
    assert fake.calls == []
    alerts = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'channel_off_shelf'")
    assert alerts and alerts[0]['status'] == 'open'
    listing = ds.query(
        'SELECT * FROM channel_listings WHERE id = ?', [listing_id])[0]
    assert listing['sync_status'] == 'blocked'
    assert listing['last_error'] == 'OFF_SHELF_THRESHOLD'
    conn.execute(
        'UPDATE inventory_balances SET qty_on_hand = 30 WHERE item_id = ? '
        'AND location_id = ?', [ITEM_ID, LOCATION_ID])
    conn.commit()
    second = service.sync_listing(
        listing_id, moment=MOMENT, actor='tester', adapter=fake)
    assert second['status'] == 'synced' and second['resumed'] is True
    assert len(fake.calls) == 1
    pushed = fake.calls[0][1][0]
    assert pushed['qty'] == 28
    listing = ds.query(
        'SELECT * FROM channel_listings WHERE id = ?', [listing_id])[0]
    assert listing['sync_status'] == 'synced'
    assert listing['last_synced_qty'] == 28
    assert listing['last_error'] is None
    alerts = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'channel_off_shelf'")
    assert alerts and alerts[0]['status'] == 'resolved'


def test_manual_mode_skips_auto_but_manual_trigger_syncs():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    listing_id = add_listing(ds, shop_id, stock_sync_mode='manual')
    service = ChannelInventorySyncService(ds)
    fake = _FakeAdapter()
    auto = service.sync_listing(
        listing_id, moment=MOMENT, adapter=fake)
    assert auto['status'] == 'skipped'
    assert auto['reason'] == 'MANUAL_SYNC_MODE'
    assert fake.calls == []
    manual = service.sync_listing(
        listing_id, moment=MOMENT, adapter=fake, manual_trigger=True)
    assert manual['status'] == 'synced'
    assert manual['pushed']['price'] is None


def test_fixed_virtual_capped_and_rejected_when_approval_revoked():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    listing_id = add_listing(
        ds, shop_id, stock_sync_mode='fixed_virtual',
        virtual_stock_qty=5, fixed_virtual_approval_id=1,
        price_sync_mode='ratio', price_ratio=1.2, platform_price=100)
    service = ChannelInventorySyncService(ds)
    report = service.compute_report(listing_id, moment=MOMENT)
    assert report['virtual_applied'] is True
    assert report['platform_report_qty'] == 5
    conn.execute("UPDATE approvals SET status = 'pending' WHERE id = 1")
    conn.commit()
    with pytest.raises(OmniError) as exc:
        service.compute_report(listing_id, moment=MOMENT)
    assert exc.value.code == 'VIRTUAL_STOCK_NOT_ALLOWED'


def test_debounce_merges_within_window_and_event_fanout():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    listing_id = add_listing(ds, shop_id)
    service = ChannelInventorySyncService(ds)
    first = service.enqueue_sync_task(
        listing_id, trigger='event', moment='2026-12-15 10:00:00')
    second = service.enqueue_sync_task(
        listing_id, trigger='stock_change', moment='2026-12-15 10:00:10')
    third = service.enqueue_sync_task(
        listing_id, trigger='stock_change', moment='2026-12-15 10:01:00')
    assert first['merged'] is False
    assert second['merged'] is True
    assert second['task_id'] == first['task_id']
    assert third['merged'] is False
    assert third['code'] != first['code']
    bucket_tasks = ds.query(
        "SELECT * FROM tasks WHERE code LIKE 'channel_stock_sync:%'")
    assert len(bucket_tasks) == 2
    events = service.on_stock_event(
        ITEM_ID, moment='2026-12-15 10:02:00')
    assert len(events) == 1
    assert events[0]['listing_id'] == listing_id
    assert events[0]['merged'] is False


def test_failed_push_retry_then_dead_letter_task():
    conn, ds, shop_id = _setup(dead_letter_threshold=3)
    listing_id = add_listing(ds, shop_id)
    service = ChannelInventorySyncService(ds)
    failing = _FakeAdapter(response={'accepted': 0, 'failed': 1,
                                     'error': 'PUSH_REJECTED'})
    first = service.sync_listing(
        listing_id, moment=MOMENT, adapter=failing, attempt=1)
    assert first['status'] == 'failed'
    assert first['retryable'] is True
    assert first['dead_letter_task_id'] is None
    second = service.sync_listing(
        listing_id, moment=MOMENT, adapter=failing, attempt=2)
    assert second['retryable'] is True
    third = service.sync_listing(
        listing_id, moment=MOMENT, adapter=failing, attempt=3)
    assert third['status'] == 'failed'
    assert third['retryable'] is False
    assert third['dead_letter_task_id']
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_key LIKE 'channel_sync_dead_letter:%'")
    assert tasks and tasks[0]['alert_type'] == 'channel_stock_sync_failed'
    assert len(tasks) == 1 and tasks[0]['status'] == 'open'
    listing = ds.query(
        'SELECT * FROM channel_listings WHERE id = ?', [listing_id])[0]
    assert listing['sync_status'] == 'failed'
    assert listing['last_error']


def test_readback_mismatch_creates_conflict_task_without_overwrite():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    _seed_internal_price(conn, 100.0)
    listing_id = add_listing(ds, shop_id, price_sync_mode='ratio',
                             price_ratio=1.1)
    service = ChannelInventorySyncService(ds)
    fake = _FakeAdapter()
    synced = service.sync_listing(
        listing_id, moment=MOMENT, actor='tester', adapter=fake)
    assert synced['status'] == 'synced'
    assert synced['pushed']['price'] == 110.0
    before = ds.query(
        'SELECT last_synced_qty FROM channel_listings WHERE id = ?',
        [listing_id])[0]
    assert before['last_synced_qty'] == 10
    conflict = service.sync_listing(
        listing_id, moment=MOMENT, actor='tester', adapter=fake,
        readback_qty=7)
    assert conflict['status'] == 'conflict'
    assert conflict['expected_qty'] == 10
    assert conflict['readback_qty'] == 7
    assert conflict['task_id']
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_key LIKE 'channel_sync_conflict:%'")
    assert tasks and tasks[0]['alert_type'] == 'channel_stock_sync_failed'
    assert len(tasks) == 1 and tasks[0]['status'] == 'open'
    listing = ds.query(
        'SELECT * FROM channel_listings WHERE id = ?', [listing_id])[0]
    assert listing['sync_status'] == 'failed'
    assert listing['last_error'] == 'PLATFORM_READBACK_MISMATCH'
    assert listing['last_synced_qty'] == 10


def test_follow_rate_table_price_uses_internal_rate_record_not_platform():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    _seed_internal_price(conn, 100.0)
    listing_id = add_listing(ds, shop_id,
                             price_sync_mode='follow_rate_table',
                             platform_price=999)
    service = ChannelInventorySyncService(ds)
    fake = _FakeAdapter()
    synced = service.sync_listing(
        listing_id, moment=MOMENT, actor='tester', adapter=fake)
    assert synced['status'] == 'synced'
    assert synced['pushed']['price'] == 100.0
    listing = ds.query(
        'SELECT * FROM channel_listings WHERE id = ?', [listing_id])[0]
    assert listing['last_synced_price'] == 100.0
    assert listing['platform_price'] == 999
    records = ds.query('SELECT rate FROM rate_records WHERE status = ?',
                       ['active'])
    assert records and records[0]['rate'] == 100.0


def test_follow_rate_table_requires_internal_price_despite_platform_mirror():
    conn, ds, shop_id = _setup(qty_on_hand=10)
    listing_id = add_listing(ds, shop_id,
                             price_sync_mode='follow_rate_table',
                             platform_price=999)
    service = ChannelInventorySyncService(ds)
    fake = _FakeAdapter()
    synced = service.sync_listing(
        listing_id, moment=MOMENT, actor='tester', adapter=fake)
    assert synced['status'] == 'synced'
    assert synced['pushed']['price'] is None


def test_sync_service_keeps_single_inventory_source():
    path = Path(__file__).resolve().parents[2] / 'services' / (
        'channel_inventory_sync_service.py')
    upper = path.read_text(encoding='utf-8').upper()
    for forbidden in ('INSERT INTO INVENTORY_', 'UPDATE INVENTORY_',
                      'DELETE FROM INVENTORY_', 'ATP_BASE ='):
        assert forbidden not in upper, forbidden


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
