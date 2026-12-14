# ALLOW_RAW_SQL: 用例在内存库自建 R1 表（v560 DDL）与最小 locations 种子
# -*- coding: utf-8 -*-
"""零售 R1.5：`GET /api/v1/retail/stores/<id>` 契约测试（§12.7.1 D-7）。

校验：
  1. 可营业 → 200 + ``store_open.open=true`` + 营业日；
  2. 营业日历闭店 → 仍 200，``open=false`` 且 ``reason=calendar_closed``；
  3. 门店未配置 profile → 404 ``STORE_PROFILE_MISSING``；
  4. 门店暂停营业 → 200，``reason=profile_inactive``。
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
NO_PROFILE_STORE_ID = 13

LOCATIONS_DDL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    location_type TEXT,
    warehouse_role TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER
)
"""


@pytest.fixture
def client():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.execute(LOCATIONS_DDL)
    for table in TABLE_ORDER:
        conn.execute(TABLE_SQLS[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    data_source = MemDataSource(conn)
    for loc_id in (STORE_ID, NO_PROFILE_STORE_ID):
        data_source.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': 'store',
            'status': 'active', 'tenant_id': 1})
    data_source.insert('store_profiles', {
        'id': 100, 'location_id': STORE_ID, 'franchise_type': 'direct',
        'price_control_mode': 'central', 'day_cutoff_time': '00:00',
        'status': 'active', 'tenant_id': 1})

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
