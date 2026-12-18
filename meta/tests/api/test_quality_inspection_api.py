# -*- coding: utf-8 -*-
"""质量检验 API 契约（T9 / W4 出口）。

覆盖:
  · 未登录 401 / 无权限 403
  · 手工建单 → 录入结果 → 判定 全链（HTTP 层）
"""

import sqlite3
from contextlib import contextmanager

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api import quality_inspection_api
from meta.services import auth_middleware
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    seed_quality_fixture,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

USER = {'id': 7, 'user_id': 7, 'username': 'inspector', 'name': 'inspector',
        'permissions': ['*'], 'token_version': 0}


class _MemDS:
    """最小 data_source 适配：raw sqlite + query 返回 dict。"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def query(self, sql, params=()):
        cursor = self.conn.execute(sql, params)
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @contextmanager
    def transaction(self):
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise


@pytest.fixture()
def ds():
    conn = _tds.new_compat_conn()
    create_tables(conn, QUALITY_TABLES)
    seed_quality_fixture(conn)
    conn.commit()
    try:
        yield _MemDS(conn)
    finally:
        conn.close()


@pytest.fixture()
def app(ds, monkeypatch):
    monkeypatch.setattr(quality_inspection_api, '_data_source', lambda: ds)
    monkeypatch.setattr(quality_inspection_api, '_allowed', lambda permission: True)
    application = Flask(__name__)
    application.config['TESTING'] = True
    application.register_blueprint(quality_inspection_api.quality_inspection_bp)
    return application


@pytest.fixture()
def client(app, monkeypatch):
    monkeypatch.setattr(auth_middleware.token_blacklist_service,
                        'is_blacklisted', lambda token: False)
    monkeypatch.setattr(auth_middleware.TokenService, 'verify_token',
                        staticmethod(lambda token: dict(USER)))
    test_client = app.test_client()
    test_client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer test-token'
    return test_client


def test_requires_login(app):
    assert app.test_client().get(
        '/api/v1/quality/inspections').status_code == 401


def test_forbidden_without_permission(client, monkeypatch):
    monkeypatch.setattr(quality_inspection_api, '_allowed',
                        lambda permission: False)
    response = client.get('/api/v1/quality/inspections')
    assert response.status_code == 403
    assert response.get_json()['success'] is False


def test_manual_create_to_complete_chain(client):
    created = client.post('/api/v1/quality/inspections', json={
        'org_id': 1, 'item_id': 1, 'batch_id': 1, 'uom_id': 1,
        'lot_qty': 10, 'inspection_date': '2026-11-22'})
    body = created.get_json()
    assert created.status_code == 200, body
    inspection_id = body['data']['inspection_id']

    detail = client.get('/api/v1/quality/inspections/{0}'.format(inspection_id))
    data = detail.get_json()['data']
    assert data['status'] == 'pending'
    assert data['lines'], '计划行应生成检验行'
    line_id = data['lines'][0]['id']

    started = client.post(
        '/api/v1/quality/inspections/{0}/start'.format(inspection_id))
    assert started.status_code == 200, started.get_json()
    assert started.get_json()['data']['status'] == 'in_progress'

    saved = client.post(
        '/api/v1/quality/inspections/{0}/results'.format(inspection_id),
        json={'lines': [{'id': line_id, 'result_value': '5'}]})
    assert saved.status_code == 200, saved.get_json()
    assert saved.get_json()['data']['result'] == 'pass'

    done = client.post(
        '/api/v1/quality/inspections/{0}/complete'.format(inspection_id),
        json={'disposition': 'accept'})
    result = done.get_json()
    assert done.status_code == 200, result
    assert result['data']['status'] == 'accepted'
    assert result['data']['disposition'] == 'accept'


def test_manual_create_requires_anchor(client):
    response = client.post('/api/v1/quality/inspections', json={'org_id': 1})
    body = response.get_json()
    assert response.status_code == 400
    assert body['code'] == 'QUALITY_NO_INVENTORY_ANCHOR'
