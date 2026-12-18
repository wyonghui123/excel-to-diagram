# ALLOW_RAW_SQL: 用例在内存库自建最小 retail_transactions 夹具
# -*- coding: utf-8 -*-
"""零售 R-14：按会员标识反查原单只读端点契约。"""

import sqlite3

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.retail_api import init_services, retail_bp  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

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
    conn = _tds.new_compat_conn()
    conn.execute(
        'CREATE TABLE retail_transactions ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER, '
        'register_id INTEGER, shift_id INTEGER, business_date TEXT, '
        'receipt_no TEXT, member_ref TEXT, status TEXT DEFAULT \'posted\', '
        'net_amount REAL DEFAULT 0, tenant_id INTEGER DEFAULT 1)')
    ds = MemDataSource(conn)
    for row in (
            {'store_id': 10, 'receipt_no': 'R-1', 'member_ref': 'M-001',
             'business_date': '2026-12-14', 'tenant_id': 1},
            {'store_id': 11, 'receipt_no': 'R-2', 'member_ref': 'M-001',
             'business_date': '2026-12-15', 'tenant_id': 1},
            {'store_id': 10, 'receipt_no': 'R-3', 'member_ref': 'M-002',
             'business_date': '2026-12-15', 'tenant_id': 1}):
        ds.insert('retail_transactions', row)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(retail_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer test-token'})
    yield client
    conn.close()


def test_member_lookup_returns_transactions_desc(client):
    resp = client.get('/api/v1/retail/transactions?member_ref=M-001')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['success'] is True
    rows = body['data']['transactions']
    assert [row['receipt_no'] for row in rows] == ['R-2', 'R-1']
    filtered = client.get(
        '/api/v1/retail/transactions?member_ref=M-001&store_id=10')
    assert [row['receipt_no'] for row in
            filtered.get_json()['data']['transactions']] == ['R-1']


def test_member_lookup_requires_member_ref(client):
    resp = client.get('/api/v1/retail/transactions')
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'RETAIL_TXN_MEMBER_REF_REQUIRED'
