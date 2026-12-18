# ALLOW_RAW_SQL: 复用 R5 服务层内存夹具（v575 DDL + 可退投影视图 + 最小门店 / 交易夹具）
# -*- coding: utf-8 -*-
"""零售 R5：退货端点契约（§12.7.13 G）。

覆盖 5 个端点：POST 建单 / POST 过账 / POST 冲正 / GET 读单 / GET 可退行投影，
以及 409 幂等冲突、404 不存在、400 校验失败。
"""

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

import sqlite3  # noqa: E402

from meta.api.retail_api import init_services, retail_bp  # noqa: E402
from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.migrations import v576__retail_return_inventory_align as v576  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.service.retail import (  # noqa: E402
    test_retail_return_service as r5_fixture,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

BASE_URL = '/api/v1/retail/returns'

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


def _build_env():
    conn = _tds.new_compat_conn()
    for ddl in r5_fixture.FIXTURE_DDL:
        conn.execute(ddl)
    for sql in v575.INDEX_SQLS:
        conn.execute(sql)
    conn.execute('CREATE VIEW v_retail_returnable_lines AS\n%s'
                 % v576.VIEW_RETURNABLE_SQL)
    conn.execute('CREATE VIEW v_retail_return_payment_summary AS\n%s'
                 % v575.VIEW_PAYMENT_SUMMARY_SQL)
    ds = MemDataSource(conn)
    ds.insert('locations', {
        'id': r5_fixture.STORE_ID, 'code': 'S010', 'name': '门店10',
        'org_id': 1, 'warehouse_role': 'store', 'status': 'active',
        'tenant_id': 1})
    ds.insert('store_profiles', {
        'id': 100, 'location_id': r5_fixture.STORE_ID, 'status': 'active',
        'day_cutoff_time': '00:00', 'return_window_days': 0,
        'price_adjust_window_days': 0, 'tenant_id': 1})
    ds.insert('store_cash_registers', {
        'id': r5_fixture.REGISTER_ID, 'store_id': r5_fixture.STORE_ID,
        'device_id': 'POS-03', 'status': 'active', 'tenant_id': 1})
    ds.insert('store_shifts', {
        'id': r5_fixture.SHIFT_ID, 'store_id': r5_fixture.STORE_ID,
        'register_id': r5_fixture.REGISTER_ID, 'status': 'open',
        'business_date': r5_fixture._today(), 'tenant_id': 1})
    ds.insert('items', {
        'id': r5_fixture.ITEM_A, 'code': 'I-A', 'name': '商品A',
        'base_uom': r5_fixture.UOM_ID, 'is_weighted': 0,
        'is_returnable': 1, 'tenant_id': 1})
    r5_fixture._seed_transaction(ds)
    return {'conn': conn, 'ds': ds}


@pytest.fixture
def client():
    context = _build_env()
    app = Flask(__name__)
    app.register_blueprint(retail_bp)
    init_services(context['ds'])
    with app.test_client() as test_client:
        test_client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer test-token'
        yield test_client, context['ds']
    context['conn'].close()


def _payload(**overrides):
    payload = {
        'store_id': r5_fixture.STORE_ID,
        'register_id': r5_fixture.REGISTER_ID,
        'shift_id': r5_fixture.SHIFT_ID,
        'device_id': 'POS-03',
        'local_seq': 1287,
        'occurred_at': r5_fixture._today() + ' 10:00:00',
        'operated_by_employee_id': r5_fixture.EMPLOYEE_ID,
        'original_transaction_id': r5_fixture.TXN_ID,
        'return_type': 'customer',
        'refund_tender_mode': 'same_as_original',
        'lines': [{
            'original_line_id': r5_fixture.LINE_A,
            'item_id': r5_fixture.ITEM_A,
            'uom_id': r5_fixture.UOM_ID,
            'quantity': 1, 'reason_code': 'quality',
            'inventory_disposition': 'restock',
        }],
    }
    payload.update(overrides)
    return payload


def test_full_flow_create_post_get_reverse(client):
    test_client, _ds = client
    created = test_client.post(BASE_URL, json=_payload())
    assert created.status_code == 200
    body = created.get_json()['data']
    assert body['status'] == 'approved'
    assert body['refund_total'] == pytest.approx(10)
    return_id = body['return_id']

    replay = test_client.post(BASE_URL, json=_payload())
    assert replay.status_code == 200
    assert replay.get_json()['data']['duplicate'] is True

    posted = test_client.post('%s/%s/post' % (BASE_URL, return_id), json={})
    assert posted.status_code == 200
    posted_body = posted.get_json()['data']
    assert posted_body['status'] == 'posted'
    assert posted_body['refund_payment_ids']

    read = test_client.get('%s/%s' % (BASE_URL, return_id))
    assert read.status_code == 200
    read_body = read.get_json()['data']
    assert read_body['return']['status'] == 'posted'
    assert read_body['payments'][0]['tender_type'] == 'cash'

    reversed_resp = test_client.post(
        '%s/%s/reverse' % (BASE_URL, return_id), json={'reason': '误操作'})
    assert reversed_resp.status_code == 200
    assert reversed_resp.get_json()['data']['original_status'] == 'reversed'


def test_returnable_lines_endpoint(client):
    test_client, _ds = client
    response = test_client.get(
        '%s/returnable-lines?transaction_no=S010-500' % BASE_URL)
    assert response.status_code == 200
    lines = response.get_json()['data']['lines']
    assert len(lines) == 2
    assert all(row['returnable_qty'] > 0 for row in lines)


def test_idempotency_conflict_returns_409(client):
    test_client, _ds = client
    assert test_client.post(BASE_URL, json=_payload()).status_code == 200
    conflict = test_client.post(BASE_URL, json=_payload(lines=[{
        'original_line_id': r5_fixture.LINE_A,
        'item_id': r5_fixture.ITEM_A,
        'uom_id': r5_fixture.UOM_ID,
        'quantity': 2, 'reason_code': 'quality',
        'inventory_disposition': 'restock'}]))
    assert conflict.status_code == 409
    assert conflict.get_json()['code'] == 'RETAIL_RETURN_IDEMPOTENCY_CONFLICT'


def test_missing_return_returns_404_and_validation_400(client):
    test_client, _ds = client
    assert test_client.get('%s/999999' % BASE_URL).status_code == 404
    bad = test_client.post(BASE_URL, json=_payload(lines=[]))
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'RETAIL_RETURN_REQUIRED_FIELD'


def test_reverse_stock_doc_conflict_returns_409_not_500(client):
    """D-R100：库存域无法否（回库单已 posted）返回稳定 409 而非 500。"""
    test_client, ds = client
    created = test_client.post(BASE_URL, json=_payload()).get_json()['data']
    return_id = created['return_id']
    posted = test_client.post('%s/%s/post' % (BASE_URL, return_id), json={})
    assert posted.status_code == 200
    delivery = ds.query(
        "SELECT id FROM deliveries WHERE doc_type = 'retail_return'")[0]
    ds.update('deliveries', delivery['id'], {'status': 'posted'})

    response = test_client.post(
        '%s/%s/reverse' % (BASE_URL, return_id), json={'reason': '冲正'})
    assert response.status_code == 409
    assert response.get_json()['code'] == \
        'RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED'
    current = test_client.get('%s/%s' % (BASE_URL, return_id))
    assert current.get_json()['data']['return']['status'] == 'posted'


def test_offline_forbidden_maps_to_400(client):
    """离线动作白名单拒绝 → 稳定 400 + OFFLINE_ACTION_FORBIDDEN。"""
    test_client, ds = client
    r5_fixture._param(
        ds, 'retail.offline_action_matrix',
        '{"actions": [], "tx_tenders": [], "refund_tenders": []}')
    response = test_client.post(
        BASE_URL, json=_payload(is_offline=True))
    assert response.status_code == 400
    assert response.get_json()['code'] == 'OFFLINE_ACTION_FORBIDDEN'


def test_post_and_reverse_require_state(client):
    test_client, _ds = client
    created = test_client.post(BASE_URL, json=_payload(lines=[{
        'original_line_id': r5_fixture.LINE_A,
        'item_id': r5_fixture.ITEM_A,
        'uom_id': r5_fixture.UOM_ID,
        'quantity': 3, 'reason_code': 'quality',
        'inventory_disposition': 'restock'}])).get_json()
    assert created['code'] == 'RETAIL_RETURN_OVER_RETURN'
