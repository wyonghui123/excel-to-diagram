# ALLOW_RAW_SQL: 复用服务层内存夹具（v570 DDL + 最小门店 / 班次 / 支付）
# -*- coding: utf-8 -*-
"""零售 R6：日结端点契约（§12.7.11 D）。

覆盖 5 个端点：POST 建单 / reconcile / close / GET 快照 / GET payments，
以及 closed 重算 409、缺声明 400 的错误码透传。
"""

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.retail_api import init_services, retail_bp  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.service.retail.test_store_day_close_service import (  # noqa: E402
    BUSINESS_DATE, EMPLOYEE_ID, STORE_ID, _build_env,
)

BASE_URL = '/api/v1/retail/day-close'

# [D14-02] 端点已接入登录/权限守卫：测试以管理员登录态访问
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


@pytest.fixture
def client():
    context = _build_env()
    app = Flask(__name__)
    app.register_blueprint(retail_bp)
    init_services(context['ds'])
    with app.test_client() as test_client:
        test_client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer test-token'
        yield test_client, context
    context['conn'].close()


def _create(client):
    response = client.post('/api/v1/retail/day-close', json={
        'store_id': STORE_ID, 'business_date': BUSINESS_DATE})
    assert response.status_code == 200
    return response.get_json()['data']


def test_create_day_close_is_idempotent(client):
    test_client, _context = client
    first = _create(test_client)
    second = _create(test_client)
    assert first['day_close_id'] == second['day_close_id']
    assert first['status'] == 'open'


def test_reconcile_and_get_snapshot(client):
    test_client, _context = client
    day = _create(test_client)
    response = test_client.post(
        '%s/%s/reconcile' % (BASE_URL, day['day_close_id']))
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['status'] == 'balanced'
    assert len(data['lines']) == 2
    assert data['diff_total'] == 0.0

    read = test_client.get('%s/%s' % (BASE_URL, day['day_close_id']))
    assert read.status_code == 200
    body = read.get_json()['data']
    assert body['blockers']['open_shift_count'] == 0
    assert body['late_transaction_count'] == 0


def test_close_endpoint_is_idempotent(client):
    test_client, _context = client
    day = _create(test_client)
    test_client.post('%s/%s/reconcile' % (BASE_URL, day['day_close_id']))
    payload = {'closed_by_employee_id': EMPLOYEE_ID}
    first = test_client.post(
        '%s/%s/close' % (BASE_URL, day['day_close_id']), json=payload)
    assert first.status_code == 200
    assert first.get_json()['data']['status'] == 'closed'
    assert first.get_json()['data']['duplicate'] is False

    second = test_client.post(
        '%s/%s/close' % (BASE_URL, day['day_close_id']), json=payload)
    assert second.status_code == 200
    assert second.get_json()['data']['duplicate'] is True


def test_reconcile_after_close_returns_409(client):
    test_client, _context = client
    day = _create(test_client)
    test_client.post('%s/%s/reconcile' % (BASE_URL, day['day_close_id']))
    test_client.post('%s/%s/close' % (BASE_URL, day['day_close_id']),
                     json={'closed_by_employee_id': EMPLOYEE_ID})
    response = test_client.post(
        '%s/%s/reconcile' % (BASE_URL, day['day_close_id']))
    assert response.status_code == 409
    assert response.get_json()['code'] == 'RETAIL_DAY_CLOSE_LOCKED'


def test_payments_drilldown(client):
    test_client, _context = client
    day = _create(test_client)
    response = test_client.get(
        '%s/%s/payments?tender_type=cash'
        % (BASE_URL, day['day_close_id']))
    assert response.status_code == 200
    data = response.get_json()['data']
    assert data['payment_ids'] == [1]
    assert all(row['tender_type'] == 'cash' for row in data['payments'])


def test_missing_declaration_returns_400():
    context = _build_env(card_declared=False)
    try:
        app = Flask(__name__)
        app.register_blueprint(retail_bp)
        init_services(context['ds'])
        with app.test_client() as test_client:
            test_client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer test-token'
            day = _create(test_client)
            response = test_client.post(
                '%s/%s/close' % (BASE_URL, day['day_close_id']),
                json={'closed_by_employee_id': EMPLOYEE_ID})
        assert response.status_code == 400
        assert response.get_json()['code'] == \
            'RETAIL_DAY_CLOSE_DECLARATION_MISSING'
    finally:
        context['conn'].close()


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
