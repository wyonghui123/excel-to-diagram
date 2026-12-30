# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件直查/直写审计表构造查询夹具，属接口级集成测试
"""PII 访问审计查询接口测试（子规格 D-PII-07 / §7.4）。

覆盖:
  1. 鉴权：未登录 401；无 access_audit:read → 403；
  2. 区间：必填 / 非法 / from>to / 跨度 > 31 天 → 400；
  3. 查询：租户隔离、DESC 排序、仅返回元数据列、分页；
  4. 过滤：user_id/object_type/field/result/purpose_code；
  5. 查询本身写 action='query' 审计（含时段与过滤条件）。
"""
from datetime import datetime

import pytest
from flask import Flask

import meta.services.auth_middleware as auth_mw
from meta.api.access_audit_api import access_audit_bp, init_access_audit_api
from meta.tests.test_db_support import new_compat_conn

AUTH = {'Authorization': 'Bearer test-token'}

DEFAULT_USER = {'user_id': 7, 'username': 'auditor', 'permissions': ['*']}

#: 固定的历史区间，避免与“查询动作自身”的当天审计互相干扰
RANGE = {'from': '2025-03-01', 'to': '2025-03-31'}


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    user = dict(DEFAULT_USER)

    @classmethod
    def verify_token(cls, token):
        return dict(cls.user)


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    _FakeTokenService.user = dict(DEFAULT_USER)
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setenv('APP_ENV', 'test')


@pytest.fixture()
def ds(tmp_path):
    """后端无关审计表夹具（列与 v464 access_audit_logs 对齐）。"""
    conn = new_compat_conn('access_audit.db')
    conn.execute(
        'CREATE TABLE IF NOT EXISTS access_audit_logs ('
        'id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, user_id INTEGER, '
        "user_name TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, "
        'object_type TEXT NOT NULL, object_id INTEGER, '
        "field_name TEXT NOT NULL DEFAULT '', purpose_code TEXT NOT NULL, "
        "reason TEXT NOT NULL DEFAULT '', result TEXT NOT NULL, "
        "deny_reason TEXT NOT NULL DEFAULT '', ip_address TEXT NOT NULL DEFAULT '', "
        "user_agent TEXT NOT NULL DEFAULT '', trace_id TEXT NOT NULL DEFAULT '', "
        "request_id TEXT NOT NULL DEFAULT '', approval_instance_id INTEGER, "
        'created_at TEXT NOT NULL)')
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture()
def client(ds):
    app = Flask(__name__)
    app.config['TESTING'] = True
    init_access_audit_api(ds)
    app.register_blueprint(access_audit_bp)
    return app.test_client()


def _seed(ds, *, created_at='2025-03-10T10:00:00', tenant_id=1, user_id=7,
          object_type='person_bank_account', field_name='account_no',
          action='pii_reveal', result='success', purpose_code='payroll_processing',
          reason='seed', deny_reason=''):
    return ds.insert('access_audit_logs', {
        'tenant_id': tenant_id,
        'user_id': user_id,
        'user_name': 'u%d' % user_id,
        'action': action,
        'object_type': object_type,
        'object_id': 1,
        'field_name': field_name,
        'purpose_code': purpose_code,
        'reason': reason,
        'result': result,
        'deny_reason': deny_reason,
        'created_at': created_at,
    })


def _get(client, **params):
    query = dict(RANGE)
    query.update(params)
    return client.get('/api/v2/security/access-audit', query_string=query,
                      headers=AUTH)


class TestAuth:
    def test_unauthenticated(self, client):
        resp = client.get('/api/v2/security/access-audit',
                          query_string=RANGE)
        assert resp.status_code == 401

    def test_without_permission(self, client):
        _FakeTokenService.user = {'user_id': 7, 'username': 'auditor',
                                  'permissions': ['person_bank_account:read']}
        resp = _get(client)
        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'AUDIT_FORBIDDEN'


class TestRange:
    def test_required(self, client):
        resp = client.get('/api/v2/security/access-audit',
                          query_string={'from': '2025-03-01'}, headers=AUTH)
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_RANGE_REQUIRED'

    def test_invalid_format(self, client):
        resp = _get(client, **{'from': 'not-a-date'})
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_RANGE_INVALID'

    def test_from_after_to(self, client):
        resp = _get(client, **{'from': '2025-03-31', 'to': '2025-03-01'})
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_RANGE_INVALID'

    def test_span_over_31_days(self, client):
        resp = _get(client, **{'from': '2025-01-01', 'to': '2025-02-15'})
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_RANGE_TOO_WIDE'


class TestQuery:
    def test_success_metadata_only_and_tenant_isolation(self, ds, client):
        _seed(ds, created_at='2025-03-10T10:00:00')
        _seed(ds, created_at='2025-03-20T10:00:00', result='denied',
              deny_reason='PII_FORBIDDEN')
        _seed(ds, created_at='2025-03-15T10:00:00', tenant_id=2)
        _seed(ds, created_at='2025-02-15T10:00:00')  # 区间外

        resp = _get(client)
        assert resp.status_code == 200
        body = resp.get_json()['data']
        assert body['total'] == 2
        assert body['page'] == 1 and body['page_size'] == 20
        times = [item['created_at'] for item in body['items']]
        assert times == ['2025-03-20T10:00:00', '2025-03-10T10:00:00']
        allowed = {
            'id', 'tenant_id', 'user_id', 'user_name', 'action',
            'object_type', 'object_id', 'field_name', 'purpose_code',
            'reason', 'result', 'deny_reason', 'ip_address', 'user_agent',
            'trace_id', 'request_id', 'approval_instance_id', 'created_at',
        }
        assert set(body['items'][0]) <= allowed

    def test_filters_and_field_mapping(self, ds, client):
        _seed(ds, created_at='2025-03-10T10:00:00', result='success')
        _seed(ds, created_at='2025-03-11T10:00:00', result='denied',
              field_name='iban')
        _seed(ds, created_at='2025-03-12T10:00:00', result='denied',
              field_name='iban', user_id=9)

        resp = _get(client, result='denied', field='iban', user_id=7)
        body = resp.get_json()['data']
        assert body['total'] == 1
        assert body['items'][0]['created_at'] == '2025-03-11T10:00:00'

    def test_invalid_result_filter(self, client):
        resp = _get(client, result='maybe')
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_FILTER_INVALID'

    def test_invalid_user_id_filter(self, client):
        resp = _get(client, user_id='abc')
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_FILTER_INVALID'

    def test_pagination(self, ds, client):
        for day in (10, 11, 12):
            _seed(ds, created_at='2025-03-%02dT10:00:00' % day)

        resp = _get(client, page=2, size=2)
        body = resp.get_json()['data']
        assert body['total'] == 3
        assert body['page'] == 2 and body['page_size'] == 2
        assert [item['created_at'] for item in body['items']] == [
            '2025-03-10T10:00:00']

    @pytest.mark.parametrize('params', [
        {'page': 0}, {'size': 0}, {'size': 201}, {'page': 'x'},
    ])
    def test_invalid_pagination(self, client, params):
        resp = _get(client, **params)
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'AUDIT_PAGE_INVALID'

    def test_date_only_is_inclusive(self, ds, client):
        _seed(ds, created_at='2025-03-05T23:30:00')
        _seed(ds, created_at='2025-03-06T00:10:00')

        resp = _get(client, **{'from': '2025-03-05', 'to': '2025-03-05'})
        body = resp.get_json()['data']
        assert body['total'] == 1
        assert body['items'][0]['created_at'] == '2025-03-05T23:30:00'


class TestQueryAudit:
    def test_query_itself_is_audited(self, ds, client):
        resp = _get(client, result='denied', object_type='person_document')
        assert resp.status_code == 200

        row = ds.query(
            'SELECT action, object_type, user_id, purpose_code, reason, '
            'result, created_at FROM access_audit_logs WHERE action = ?',
            ['query'])[0]
        assert row['action'] == 'query'
        assert row['object_type'] == 'access_audit'
        assert int(row['user_id']) == 7
        assert row['purpose_code'] == ''
        assert row['result'] == 'success'
        assert 'from=2025-03-01T00:00:00' in row['reason']
        assert 'to=2025-03-31T23:59:59.999999' in row['reason']
        assert 'result=denied' in row['reason']
        assert 'object_type=person_document' in row['reason']
        assert row['created_at'] is not None

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
