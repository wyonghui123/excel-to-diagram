# ALLOW_RAW_SQL: 用例在内存库自建 R1 门店表、促销表与最小 pricing 规则表
# -*- coding: utf-8 -*-
"""零售 R3：``GET /api/v1/retail/prices`` 契约测试。

校验：
  1. 参数缺失 → 400；门店不存在 → 404；
  2. 未配置定表规则 → ``base_price=null`` + 原因码（不抛 500）；
  3. 门店价命中 → ``price_source_base=store``，查找序列槽位先门店后物料；
  4. 促销在基础价上叠加 → ``price_source=promotion`` + 行级快照字段。
"""

import json
import sqlite3

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.retail_api import init_services, retail_bp  # noqa: E402
from meta.migrations import v566__retail_pricing_promotion as v566  # noqa: E402
from meta.migrations import v674__promotion_rule_binding as v674  # noqa: E402
from meta.migrations.v560__retail_store_tables import (  # noqa: E402
    TABLE_ORDER, TABLE_SQLS,
)
from meta.services.pricing_determination_service import (  # noqa: E402
    PricingDeterminationService,
)
from meta.services.pricing_service import PricingService  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

STORE_ID = 10
ITEM_ID = 100

# [D14-02] 端点已接入登录守卫：测试以管理员登录态访问
TEST_USER = {
    'user_id': 1, 'id': 1, 'username': 'retail_tester',
    'permissions': ['*'], 'token_version': 0,
}


@pytest.fixture(autouse=True)
def _auth(monkeypatch):
    monkeypatch.setattr(
        TokenService, 'verify_token', staticmethod(lambda token: dict(TEST_USER)))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)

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

DETERMINATION_DDL = """
CREATE TABLE IF NOT EXISTS pricing_determinations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    status TEXT,
    valid_from TEXT,
    valid_to TEXT,
    sales_org_id INTEGER,
    order_type_id INTEGER,
    seq INTEGER,
    currency TEXT,
    calc_procedure_id INTEGER,
    lookup_sequence_id INTEGER,
    rate_table_id INTEGER,
    tenant_id INTEGER
)
"""

LOOKUP_DDL = (
    """
CREATE TABLE IF NOT EXISTS lookup_sequences (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    steps TEXT
)
""",
    """
CREATE TABLE IF NOT EXISTS key_schemas (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    key_fields TEXT
)
""",
)


@pytest.fixture
def client():
    conn = _tds.new_compat_conn()
    conn.execute(LOCATIONS_DDL)
    conn.execute(DETERMINATION_DDL)
    for ddl in LOOKUP_DDL:
        conn.execute(ddl)
    for table in TABLE_ORDER:
        conn.execute(TABLE_SQLS[table])
    for ddl in v566.TABLE_SQLS:
        conn.execute(ddl)
    v674.migrate_conn(conn)
    data_source = MemDataSource(conn)
    data_source.insert('locations', {
        'id': STORE_ID, 'code': 'S10', 'name': '门店10',
        'location_type': 'warehouse', 'warehouse_role': 'store',
        'status': 'active', 'org_id': 1, 'tenant_id': 1})
    data_source.insert('store_profiles', {
        'id': 100, 'location_id': STORE_ID, 'franchise_type': 'direct',
        'price_control_mode': 'central', 'day_cutoff_time': '00:00',
        'status': 'active', 'tenant_id': 1})
    # 门店价查找序列：槽位 10 = 门店 × 物料，槽位 20 = 物料（回落）
    data_source.insert('key_schemas', {
        'id': 1, 'code': 'store_item', 'name': '门店 × 物料',
        'key_fields': json.dumps(['location_id', 'item_id'])})
    data_source.insert('key_schemas', {
        'id': 2, 'code': 'KS_ITEM', 'name': '物料',
        'key_fields': json.dumps(['item_id'])})
    data_source.insert('lookup_sequences', {
        'id': 1, 'code': 'LK_STORE_ITEM', 'name': '门店价查找序列',
        'steps': json.dumps([{'seq': 10, 'key_schema_id': 1},
                             {'seq': 20, 'key_schema_id': 2}])})

    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(data_source)
    app.register_blueprint(retail_bp)
    test_client = app.test_client()
    test_client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer test-token'
    try:
        yield test_client, data_source
    finally:
        conn.close()


def test_prices_requires_store_and_items(client):
    http, _ds = client
    missing_store = http.get('/api/v1/retail/prices?item_ids=100')
    assert missing_store.status_code == 400
    assert missing_store.get_json()['code'] == 'STORE_LOCATION_REQUIRED'

    missing_items = http.get(
        '/api/v1/retail/prices?store_id=%s' % STORE_ID)
    assert missing_items.status_code == 400
    assert missing_items.get_json()['code'] == 'ITEM_IDS_REQUIRED'


def test_prices_unknown_store_is_404(client):
    http, _ds = client
    response = http.get('/api/v1/retail/prices?store_id=999&item_ids=100')
    assert response.status_code == 404
    assert response.get_json()['code'] == 'STORE_LOCATION_NOT_FOUND'


def test_prices_without_determination_returns_null_base(client):
    http, _ds = client
    response = http.get(
        '/api/v1/retail/prices?store_id=%s&item_ids=%s' % (STORE_ID, ITEM_ID))
    assert response.status_code == 200
    body = response.get_json()
    assert body['success'] is True
    item = body['data']['items'][0]
    assert item['item_id'] == ITEM_ID
    assert item['base_price'] is None
    assert item['reason'] == 'NO_DETERMINATION'
    assert item['unit_price'] is None


def test_prices_applies_store_price_then_promotion(client, monkeypatch):
    http, data_source = client
    captured = {}

    def fake_resolve(self, **kwargs):
        return {
            'matched': True, 'reason': None, 'rule': {'id': 1},
            'rate_table': {'id': 1, 'code': 'PL_STD'}, 'procedure_code': 'PP_STD',
            'sequence_code': 'LK_ITEM_STD',
        }

    def fake_price_line(self, *, process_code, rate_table_id, slot_keys,
                        base, sequence_code=None, valid_on=None, persist=True,
                        **kwargs):
        captured.update({'slot_keys': slot_keys,
                         'sequence_code': sequence_code,
                         'persist': persist})
        return {'net_amount': 10.0, 'hit_ids': [1],
                'traces': [{'hit_ids': [1], 'slot_seq': 10}]}

    monkeypatch.setattr(PricingDeterminationService, 'resolve', fake_resolve)
    monkeypatch.setattr(PricingService, 'price_line', fake_price_line)

    promotion_id = data_source.insert('promotions', {
        'code': 'P-PRICE', 'name': '九折', 'channel': 'pos', 'status': 'active',
        'valid_from': '2026-12-01 00:00', 'valid_to': '2026-12-31 00:00',
        'tenant_id': 1})
    rule_id = data_source.insert('promotion_rules', {
        'type': 'percent_off',
        'concurrency_mode': 'exclusive', 'priority': 100,
        'benefit': json.dumps({'percent': 0.1}), 'version': 3, 'tenant_id': 1})
    data_source.insert('promotion_rule_bindings', {
        'promotion_id': promotion_id, 'promotion_rule_id': rule_id,
        'priority': 100, 'status': 'active', 'tenant_id': 1})
    data_source.insert('promotion_scopes', {
        'promotion_id': promotion_id, 'scope_type': 'item',
        'scope_ref': str(ITEM_ID), 'item_id': ITEM_ID, 'tenant_id': 1})

    response = http.get(
        '/api/v1/retail/prices?store_id=%s&item_ids=%s&at=2026-12-14 20:00'
        % (STORE_ID, ITEM_ID))
    assert response.status_code == 200
    item = response.get_json()['data']['items'][0]
    assert item['base_price'] == 10.0
    assert item['price_source_base'] == 'store'
    assert item['price_source'] == 'promotion'
    assert item['unit_price'] == 9.0
    assert item['discount_amount'] == 1.0
    assert item['promotion_hits'][0]['rule_version'] == 3

    # 槽位：先门店 × 物料（带 location_id），再物料；只预览不落库
    assert captured['persist'] is False
    assert captured['slot_keys'][0] == {'location_id': STORE_ID,
                                        'item_id': ITEM_ID}
    assert captured['slot_keys'][-1] == {'item_id': ITEM_ID}


def test_store_exposes_offline_policy(client):
    http, _ds = client
    response = http.get('/api/v1/retail/stores/%s' % STORE_ID)
    assert response.status_code == 200
    policy = response.get_json()['data']['offline_policy']
    assert set(policy) == {'allow_offline_return', 'action_matrix',
                           'price_diff_threshold', 'offline_max_hours'}
    # 未配参数时 fail-closed：矩阵空、阈值与窗口为 0
    assert policy['allow_offline_return'] is False
    assert policy['action_matrix'] == {'actions': [], 'tx_tenders': [],
                                       'refund_tenders': []}
    assert policy['price_diff_threshold'] == 0
    assert policy['offline_max_hours'] == 0


def test_prices_slot_keys_fall_back_without_location():
    from meta.services.retail_price_quote import _slot_keys

    class _StubDS:
        def query(self, sql, params=None):
            return [{'steps': json.dumps(
                [{'seq': 10, 'key_schema_id': 1},
                 {'seq': 20, 'key_schema_id': 2}])}]

    class _StubPricing:
        ds = _StubDS()

        def _one(self, sql, params):
            return {'key_fields': json.dumps(
                ['location_id', 'item_id'] if params[0] == 1 else ['item_id'])}

    slots = _slot_keys(_StubPricing(), 'LK_STORE_ITEM',
                       {'location_id': None, 'item_id': 7})
    assert slots == [None, {'item_id': 7}]
