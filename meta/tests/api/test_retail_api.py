# ALLOW_RAW_SQL: 用例在内存库自建 R1 表（v560 DDL）与最小 locations 种子
# -*- coding: utf-8 -*-
"""零售 R1.5 / R2：门店只读端点契约测试。

校验：
  1. 可营业 → 200 + ``store_open.open=true`` + 营业日；
  2. 营业日历闭店 → 仍 200，``open=false`` 且 ``reason=calendar_closed``；
  3. 门店未配置 profile → 404 ``STORE_PROFILE_MISSING``；
  4. 门店暂停营业 → 200，``reason=profile_inactive``；
  5. 可售量 → 200 + ``items[{item_id,on_hand,reserved,available}]``；
     非门店 / 门店不存在 → 404，参数缺失 → 400。
"""

import sqlite3
from datetime import datetime

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.retail_api import init_services, retail_bp  # noqa: E402
from meta.migrations.v560__retail_store_tables import (  # noqa: E402
    INDEX_SQLS, TABLE_ORDER, TABLE_SQLS,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
NON_STORE_ID = 11
NO_PROFILE_STORE_ID = 13

LOCATIONS_DDL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    location_type TEXT,
    warehouse_role TEXT,
    status TEXT DEFAULT 'active',
    org_id INTEGER,
    tenant_id INTEGER
)
"""

BALANCE_DDL = """
CREATE TABLE IF NOT EXISTS inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL DEFAULT 0,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted',
    qty_on_hand REAL NOT NULL DEFAULT 0,
    qty_reserved REAL NOT NULL DEFAULT 0,
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned',
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0,
    custodian_party_id INTEGER NOT NULL DEFAULT 0,
    updated_at DATETIME,
    tenant_id INTEGER
)
"""


@pytest.fixture
def client():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.execute(LOCATIONS_DDL)
    conn.execute(BALANCE_DDL)
    for table in TABLE_ORDER:
        conn.execute(TABLE_SQLS[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    data_source = MemDataSource(conn)
    for loc_id, role in ((STORE_ID, 'store'), (NO_PROFILE_STORE_ID, 'store'),
                         (NON_STORE_ID, 'storage')):
        data_source.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': role,
            'status': 'active', 'org_id': 1, 'tenant_id': 1})
    data_source.insert('store_profiles', {
        'id': 100, 'location_id': STORE_ID, 'franchise_type': 'direct',
        'price_control_mode': 'central', 'day_cutoff_time': '00:00',
        'status': 'active', 'tenant_id': 1})
    for item_id, qty in ((100, 12), (200, 4)):
        data_source.insert('inventory_balances', {
            'org_id': 1, 'location_id': STORE_ID, 'item_id': item_id,
            'stock_status': 'unrestricted', 'qty_on_hand': qty,
            'stock_segment_type': 'owned', 'tenant_id': 1})

    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(data_source)
    app.register_blueprint(retail_bp)
    yield app.test_client(), data_source
    conn.close()


def test_store_is_open(client):
    http, _ds = client
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    assert body['data']['profile']['location_id'] == STORE_ID
    store_open = body['data']['store_open']
    assert store_open['open'] is True
    assert store_open['reason'] is None
    assert store_open['calendar_status'] == 'open'
    assert len(store_open['business_date']) == 10


def test_store_closed_by_calendar(client):
    http, data_source = client
    # 切点 00:00：当天任意时刻的营业日 = 自然日，用当天日期造闭店记录
    business_date = datetime.now().strftime('%Y-%m-%d')
    data_source.insert('store_calendars', {
        'id': 1, 'store_id': STORE_ID, 'business_date': business_date,
        'status': 'closed', 'tenant_id': 1})
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    store_open = response.get_json()['data']['store_open']
    assert store_open['open'] is False
    assert store_open['reason'] == 'calendar_closed'
    assert store_open['calendar_status'] == 'closed'


def test_store_without_profile_is_404(client):
    http, _ds = client
    response = http.get('/api/v1/retail/stores/%s' % NO_PROFILE_STORE_ID)
    assert response.status_code == 404
    body = response.get_json()
    assert body['success'] is False
    assert body['code'] == 'STORE_PROFILE_MISSING'


def test_suspended_store_is_not_open(client):
    http, data_source = client
    data_source.update('store_profiles', 100, {'status': 'suspended'})
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    store_open = response.get_json()['data']['store_open']
    assert store_open['open'] is False
    assert store_open['reason'] == 'profile_inactive'
    assert store_open['profile_status'] == 'suspended'

# ---------------------------------------------------------------------------
# GET /api/v1/retail/availability（R2）
# ---------------------------------------------------------------------------

def test_availability_returns_items(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/availability?store_id=%s&item_ids=100,200,999' % STORE_ID)
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    assert body['data']['store_id'] == STORE_ID
    items = body['data']['items']
    assert [row['item_id'] for row in items] == [100, 200, 999]
    assert [row['available'] for row in items] == [12, 4, 0]


def test_availability_requires_store_and_items(client):
    http, _ds = client
    missing_store = http.get('/api/v1/retail/availability?item_ids=100')
    assert missing_store.status_code == 400
    assert missing_store.get_json()['code'] == 'STORE_LOCATION_REQUIRED'

    missing_items = http.get(
        '/api/v1/retail/availability?store_id=%s' % STORE_ID)
    assert missing_items.status_code == 400
    assert missing_items.get_json()['code'] == 'ITEM_IDS_REQUIRED'


def test_availability_rejects_non_store_location(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/availability?store_id=%s&item_ids=100' % NON_STORE_ID)
    assert response.status_code == 404
    assert response.get_json()['code'] == 'STORE_LOCATION_NOT_STORE'


def test_availability_rejects_missing_store(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/availability?store_id=999&item_ids=100')
    assert response.status_code == 404
    assert response.get_json()['code'] == 'STORE_LOCATION_NOT_FOUND'
