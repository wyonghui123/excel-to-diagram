# ALLOW_RAW_SQL: API 测试夹具直建内存库校验审计/审批/只读聚合与 case 行
# -*- coding: utf-8 -*-
"""B2C 电商 C4-T3 平台客服入口测试：代理下单 / 补偿审批 / case 360 只读。"""
from __future__ import annotations

import json

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.ecommerce_api import ecommerce_bp, init_services  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.omni.test_omni_agent_intake import _base  # noqa: E402
from meta.tests.omni.test_omni_order_flow_service import (  # noqa: E402
    MOMENT, _create_order,
)

AUTH = {'HTTP_AUTHORIZATION': 'Bearer ecom-c4-test-token'}
ORDERS = '/api/ecommerce/orders'


@pytest.fixture
def api(monkeypatch):
    conn, ds, shop_id = _base()
    state = {'user': {'user_id': 1, 'username': 'cs01',
                      'permissions': ['*'], 'token_version': 0}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(ecommerce_bp)
    client = app.test_client()
    client.environ_base.update(AUTH)
    yield client, ds, state, conn, shop_id


def _audit_rows(ds, object_id, action):
    return ds.query(
        'SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ? '
        'AND action = ? ORDER BY id',
        ['sales_order', object_id, action])


def _decode(value):
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    return json.loads(value)


def _tables(conn):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


# ------------------------------------------------------------- 客服代理下单
def test_agent_intake_api_permission_operator_and_audit(api):
    client, ds, state, conn, shop_id = api
    _create_order(conn, 401, shop_id)

    state['user'] = {'user_id': 2, 'username': 'cs_readonly',
                     'permissions': ['sales_order:read'], 'token_version': 0}
    denied = client.post('%s/401/agent-intake' % ORDERS,
                         json={'operator_id': 'cs01'})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'

    state['user'] = {'user_id': 1, 'username': 'cs01',
                     'permissions': ['sales_order:update'],
                     'token_version': 0}
    missing = client.post('%s/401/agent-intake' % ORDERS, json={})
    assert missing.status_code == 400
    assert missing.get_json()['code'] == 'AGENT_OPERATOR_REQUIRED'
    assert not ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 401')

    ok = client.post('%s/401/agent-intake' % ORDERS,
                     json={'operator_id': 'cs01', 'now': MOMENT})
    assert ok.status_code == 200
    data = ok.get_json()['data']
    assert data['status'] == 'routed'
    assert data['routed'] is True
    order = ds.query('SELECT * FROM sales_orders WHERE id = 401')[0]
    assert order['status'] == 'confirmed'
    assert order['created_by'] == 'cs01'
    assert len(ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 401')) == 1
    audits = _audit_rows(ds, 401, 'omni_order_intake')
    assert audits
    extra = _decode(audits[-1]['extra_data'])
    assert extra['source'] == 'agent'
    assert extra['operator_id'] == 'cs01'

    # 校验未通过映射 409 VALIDATION_HOLD，不生成履约单
    _create_order(conn, 402, shop_id)
    held = client.post('%s/402/agent-intake' % ORDERS,
                       json={'operator_id': 'cs02', 'now': MOMENT,
                             'context': {'payment_status': 'unpaid'}})
    assert held.status_code == 409
    assert held.get_json()['code'] == 'VALIDATION_HOLD'
    assert not ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 402')


# --------------------------------------------------------- 补偿 / 免费补发
def test_compensation_api_threshold_approval_and_no_new_tables(api):
    client, ds, state, conn, _shop = api
    state['user'] = {'user_id': 1, 'username': 'cs01',
                     'permissions': ['sales_order:update'],
                     'token_version': 0}
    _create_order(conn, 410, None, with_ext=False)
    tables_before = _tables(conn)

    applied = client.post('%s/410/compensation' % ORDERS, json={
        'amount': 50, 'compensation_type': 'appeasement',
        'operator_id': 'cs01', 'reason': '物流延误安抚', 'now': MOMENT,
    })
    assert applied.status_code == 200
    data = applied.get_json()['data']
    assert data['status'] == 'applied'
    assert data['delegated'] == 'refund_credit_entry'
    audits = _audit_rows(ds, 410, 'omni_compensation_applied')
    assert len(audits) == 1
    assert _decode(audits[0]['new_value'])['amount'] == 50.0

    pending = client.post('%s/410/compensation' % ORDERS, json={
        'amount': 300, 'operator_id': 'cs01', 'now': MOMENT,
    })
    assert pending.status_code == 200
    pending_data = pending.get_json()['data']
    assert pending_data['status'] == 'pending_approval'
    assert pending_data['approved'] is False
    assert pending_data['requires_approval'] is True
    assert 'APPROVAL_THRESHOLD_EXCEEDED' in pending_data['reasons']
    approval_id = pending_data['approval_id']
    assert approval_id
    rows = ds.query('SELECT * FROM approvals WHERE id = ?', [approval_id])
    assert len(rows) == 1
    assert rows[0]['status'] == 'pending'
    assert rows[0]['approval_type'] == 'order_compensation'
    assert int(rows[0]['object_id']) == 410
    assert rows[0]['requested_by'] == 'cs01'
    assert len(_audit_rows(ds, 410, 'omni_compensation_pending_approval')) == 1
    assert _tables(conn) == tables_before

    # 审批通过后复用 approval_id 执行
    ds.execute("UPDATE approvals SET status = 'approved' WHERE id = ?",
               [approval_id])
    approved = client.post('%s/410/compensation' % ORDERS, json={
        'amount': 300, 'operator_id': 'cs01', 'approval_id': approval_id,
        'now': MOMENT,
    })
    assert approved.status_code == 200
    assert approved.get_json()['data']['status'] == 'applied'

    # 预算阈值参数可覆盖（复用审批阈值参数）
    _create_order(conn, 411, None, with_ext=False)
    custom = client.post('%s/411/compensation' % ORDERS, json={
        'amount': 20, 'operator_id': 'cs01', 'now': MOMENT,
        'approval_threshold_params': {
            'amount_limit': 1000, 'approval_threshold': 10,
            'count_limit': 5},
    })
    assert custom.status_code == 200
    custom_data = custom.get_json()['data']
    assert custom_data['status'] == 'pending_approval'
    assert 'APPROVAL_THRESHOLD_EXCEEDED' in custom_data['reasons']
    assert custom_data['budget']['approval_threshold'] == 10

    # 免费补发委托 reship_flow
    reship = client.post('%s/411/compensation' % ORDERS, json={
        'amount': 0, 'compensation_type': 'zero_cost_reship',
        'operator_id': 'cs01', 'now': MOMENT,
    })
    assert reship.status_code == 200
    assert reship.get_json()['data']['delegated'] == 'reship_flow'

    # 参数校验与权限
    bad = client.post('%s/411/compensation' % ORDERS, json={
        'amount': -1, 'operator_id': 'cs01'})
    assert bad.status_code == 400
    assert bad.get_json()['code'] == 'COMPENSATION_AMOUNT_INVALID'
    no_op = client.post('%s/411/compensation' % ORDERS, json={'amount': 10})
    assert no_op.status_code == 400
    assert no_op.get_json()['code'] == 'OPERATOR_REQUIRED'
    state['user'] = {'user_id': 2, 'username': 'cs_readonly',
                     'permissions': ['sales_order:read'], 'token_version': 0}
    denied = client.post('%s/411/compensation' % ORDERS,
                         json={'amount': 10, 'operator_id': 'cs01'})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'


# --------------------------------------------------------------- case 360
def test_case_360_api_readonly_and_scope(api):
    client, ds, state, conn, shop_id = api
    _create_order(conn, 420, shop_id, qty=2)
    intake = client.post('%s/420/agent-intake' % ORDERS,
                         json={'operator_id': 'cs01', 'now': MOMENT})
    assert intake.status_code == 200
    conn.execute(
        "INSERT INTO cases (id, case_no, case_type, status, title, "
        "source_object_type, source_object_id, created_at, tenant_id) "
        "VALUES (9420, 'CASE-420', 'omni_after_sale', "
        "'after_sale_prejudge', '退货申请', 'sales_order', '420', ?, 1)",
        [MOMENT])
    conn.commit()
    before = {
        table: ds.query('SELECT COUNT(*) AS n FROM %s' % table)[0]['n']
        for table in ('sales_orders', 'sales_order_lines', 'cases',
                      'fulfillment_orders', 'audit_logs')
    }

    resp = client.get('%s/420/case-360' % ORDERS)
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['sales_order_id'] == 420
    assert data['shop_id'] == shop_id
    assert data['order']['order_no'] == 'EC420'
    assert len(data['lines']) == 1
    assert len(data['cases']) == 1
    assert data['cases'][0]['case_no'] == 'CASE-420'
    assert len(data['fulfillments']) == 1
    assert isinstance(data['after_sales'], list)
    assert isinstance(data['refunds'], list)
    assert isinstance(data['events'], list)
    again = client.get('%s/420/case-360' % ORDERS)
    assert again.status_code == 200
    assert again.get_json()['data'] == data
    after = {
        table: ds.query('SELECT COUNT(*) AS n FROM %s' % table)[0]['n']
        for table in before
    }
    assert after == before

    # 无只读权限 403
    state['user'] = {'user_id': 2, 'username': 'cs_no_read',
                     'permissions': ['sales_order:update'], 'token_version': 0}
    denied = client.get('%s/420/case-360' % ORDERS)
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'forbidden'

    # 店铺范围外返回空结构（不泄漏其他店铺订单）
    state['user'] = {'user_id': 3, 'username': 'cs_other_shop',
                     'permissions': ['*'], 'shop_ids': [999999],
                     'token_version': 0}
    scoped = client.get('%s/420/case-360' % ORDERS)
    assert scoped.status_code == 200
    scoped_data = scoped.get_json()['data']
    assert scoped_data['order'] is None
    assert scoped_data['lines'] == []
    assert scoped_data['cases'] == []
    assert scoped_data['after_sales'] == []
    assert scoped_data['fulfillments'] == []
    assert scoped_data['refunds'] == []
    assert scoped_data['events'] == []


# --------------------------------------------------------------- warranty
def test_warranty_bridge_passthrough_regression():
    from meta.services.channel_after_sale_service import (
        ChannelAfterSaleService,
    )
    from meta.tests.ecommerce.test_ecommerce_after_sale_service import (
        FakeAfterSaleService, _setup,
    )
    _, ds, shop_id, _line_id = _setup()
    fake = FakeAfterSaleService()
    svc = ChannelAfterSaleService(ds, fake)
    mirror = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-WARRANTY-1',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'external_status': 'applied', 'applied_amount': 100,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    default = svc.bridge_after_sale(
        mirror['after_sale_id'], {}, actor='tester', moment=MOMENT)
    assert default['success'] is True
    assert fake.create_calls[-1]['warranty_status'] == 'none'

    mirror2 = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-WARRANTY-2',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'external_status': 'applied', 'applied_amount': 100,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    active = svc.bridge_after_sale(
        mirror2['after_sale_id'],
        {'warranty_status': 'active', 'is_quality_issue': True,
         'buyer_tier': 'vip', 'return_count_90d': 0},
        actor='tester', moment=MOMENT)
    assert active['success'] is True
    payload = fake.create_calls[-1]
    assert payload['warranty_status'] == 'active'
    assert payload['is_quality_issue'] is True
    assert payload['buyer_tier'] == 'vip'
    assert payload['return_count_90d'] == 0


# --- P2 PG 兼容（批 49）: 默认租户上下文，避免 TENANT_REQUIRE_CONTEXT 失败 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
