# -*- coding: utf-8 -*-
"""批次 C：`GET /api/v1/customer-consignment/balance` 契约与聚合。

覆盖:
  · 未授权 401 / 无权限 403
  · 200：响应契约 {success, data:{items,total}}，过滤参数透传
  · 聚合：按 customer + site + location + item 归并 owned/unrestricted 余额
"""

import os
import types
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api import customer_consignment_api
from meta.services import auth_middleware
from meta.services.customer_consignment_service import (
    CustomerConsignmentService,
)
from meta.tests.inventory_test_doubles import MemDS

USER = {'id': 7, 'user_id': 7, 'username': 'viewer', 'name': 'viewer',
        'permissions': ['*'], 'token_version': 0}


class _FakeService:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []

    def balance(self, **kwargs):
        self.calls.append(kwargs)
        return self.rows


@pytest.fixture
def app():
    application = Flask(__name__)
    application.config['TESTING'] = True
    application.register_blueprint(customer_consignment_api.customer_consignment_bp)
    return application


@pytest.fixture
def client(app, monkeypatch):
    monkeypatch.setattr(auth_middleware.token_blacklist_service,
                        'is_blacklisted', lambda token: False)
    monkeypatch.setattr(auth_middleware.TokenService, 'verify_token',
                        staticmethod(lambda token: dict(USER)))
    test_client = app.test_client()
    test_client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer test-token'
    return test_client


def test_balance_requires_login(app):
    assert app.test_client().get(
        '/api/v1/customer-consignment/balance').status_code == 401


def test_balance_forbidden_without_permission(client, monkeypatch):
    monkeypatch.setattr(
        customer_consignment_api, 'evaluate',
        lambda user, resource, action: types.SimpleNamespace(allowed=False))
    response = client.get('/api/v1/customer-consignment/balance')
    assert response.status_code == 403
    assert response.get_json()['success'] is False


def test_balance_returns_rows_and_passes_filters(client, monkeypatch):
    monkeypatch.setattr(
        customer_consignment_api, 'evaluate',
        lambda user, resource, action: types.SimpleNamespace(allowed=True))
    fake = _FakeService([{
        'customer_account_id': 501, 'site_id': 21, 'location_id': 7,
        'item_id': 900, 'uom_id': 3, 'qty': 10.0, 'amount': 0.0,
    }])
    monkeypatch.setattr(
        customer_consignment_api, 'CustomerConsignmentService',
        lambda: fake)

    response = client.get(
        '/api/v1/customer-consignment/balance?customer_id=501&item_id=900'
        '&site_id=21')

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    assert payload['data']['total'] == 1
    assert payload['data']['items'][0]['qty'] == 10.0
    assert fake.calls == [
        {'customer_id': 501, 'item_id': 900, 'site_id': 21}]


# ----------------------------------------------------------------------
# 聚合（真实服务 + 内存精简库）
# ----------------------------------------------------------------------
_BALANCE_SCHEMA = """
CREATE TABLE customer_consignment_sites (
    id INTEGER PRIMARY KEY, org_id INTEGER, customer_account_id INTEGER,
    location_id INTEGER, is_active INTEGER DEFAULT 1
);
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER, location_id INTEGER,
    item_id INTEGER, qty_on_hand REAL, stock_segment_type TEXT,
    stock_status TEXT, batch_id INTEGER, project_id INTEGER,
    project_task_id INTEGER, sales_order_line_id INTEGER,
    owner_party_id INTEGER, first_received_date TEXT
);
CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER);
"""


def _balance_env():
    conn = _p2_mem_conn()
    conn.executescript(_BALANCE_SCHEMA)
    conn.execute(
        "INSERT INTO customer_consignment_sites (id, org_id, "
        "customer_account_id, location_id, is_active) VALUES "
        '(21, 1, 501, 7, 1), (22, 1, 501, 8, 1), (23, 1, 502, 9, 1)')
    conn.execute('INSERT INTO items (id, base_uom) VALUES (900, 3)')
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        "qty_on_hand, stock_segment_type, stock_status) VALUES "
        "(1, 7, 900, 10, 'owned', 'unrestricted'), "
        "(1, 7, 900, 4, 'owned', 'unrestricted'), "
        "(1, 8, 900, 6, 'owned', 'unrestricted'), "
        "(1, 7, 900, 99, 'supplier_consignment', 'unrestricted'), "
        "(1, 7, 900, 88, 'owned', 'inspection'), "
        "(1, 9, 901, 5, 'owned', 'unrestricted')")
    conn.commit()
    return conn


def test_balance_aggregates_by_site_and_excludes_other_segments():
    service = CustomerConsignmentService(MemDS(_balance_env()))
    rows = service.balance(customer_id=501)
    assert len(rows) == 2
    first = rows[0]
    assert first['customer_account_id'] == 501
    assert first['site_id'] == 21
    assert first['location_id'] == 7
    assert first['item_id'] == 900
    assert first['uom_id'] == 3
    assert first['qty'] == pytest.approx(14.0)
    assert first['amount'] == 0.0
    assert rows[1]['site_id'] == 22
    assert rows[1]['qty'] == pytest.approx(6.0)


def test_balance_filters_by_item_and_site():
    service = CustomerConsignmentService(MemDS(_balance_env()))
    assert service.balance(customer_id=501, site_id=22)[0]['qty'] == 6.0
    assert service.balance(customer_id=501, item_id=901) == []

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
