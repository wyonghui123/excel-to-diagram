# -*- coding: utf-8 -*-
"""M9b-3 自定义字段管理 API 测试（真实服务 + 临时 SQLite）。"""
from __future__ import annotations

import pytest

from meta.services.rule_custom_field_service import RuleCustomFieldService
from meta.tests.factories.rule_ops_factory import (
    init_rule_ops_db,
    insert_decision_table,
    make_sqlite_data_source,
)


def _seed(tmp_path):
    db_path = tmp_path / 'custom_field_api.db'
    conn = init_rule_ops_db(db_path)
    ds = make_sqlite_data_source(db_path)
    return conn, ds


@pytest.fixture(scope='class')
def client():
    from meta.tests.conftest import get_shared_app
    _, test_client = get_shared_app()
    test_client.get('/api/v1/auth/dev-login?username=admin')
    return test_client


def _patch_service(monkeypatch, ds):
    import meta.api.rule_center_api as api_module
    service = RuleCustomFieldService(ds)
    monkeypatch.setattr(
        api_module, '_custom_field_service', lambda: service)
    return service


def test_custom_field_api_crud_lifecycle(client, tmp_path, monkeypatch):
    conn, ds = _seed(tmp_path)
    try:
        _patch_service(monkeypatch, ds)
        base = '/api/v2/rules/custom-fields'

        created = client.post(base, json={
            'object_id': 'sales_order',
            'field_id': 'cf_cost',
            'label': '成本',
            'data_type': 'number',
            'status': 'draft',
        })
        assert created.status_code == 200
        assert created.get_json()['data']['field_id'] == 'cf_cost'

        listed = client.get(base + '?object_id=sales_order')
        assert listed.status_code == 200
        assert listed.get_json()['data']['total'] == 1

        fetched = client.get(base + '/sales_order/cf_cost')
        assert fetched.status_code == 200
        assert fetched.get_json()['data']['status'] == 'draft'

        updated = client.put(
            base + '/sales_order/cf_cost',
            json={'label': '成本金额', 'nullable': False})
        assert updated.status_code == 200
        assert updated.get_json()['data']['label'] == '成本金额'

        activated = client.post(
            base + '/sales_order/cf_cost/status',
            json={'status': 'active'})
        assert activated.status_code == 200
        assert activated.get_json()['data']['status'] == 'active'

        renamed = client.post(
            base + '/sales_order/cf_cost/rename',
            json={'new_field_id': 'cf_cost_amount'})
        assert renamed.status_code == 200
        assert renamed.get_json()['data']['field_id'] == 'cf_cost_amount'
        assert 'cf_cost' in renamed.get_json()['data']['previous_ids']

        alias = client.get(base + '/sales_order/cf_cost')
        assert alias.status_code == 200
        assert alias.get_json()['data']['field_id'] == 'cf_cost_amount'
        assert alias.get_json()['data']['matched_alias'] == 'cf_cost'

        invalid = client.post(base, json={
            'object_id': 'sales_order', 'field_id': 'bad_id'})
        assert invalid.status_code == 400
        assert invalid.get_json()['error_code'] == 'RULE_CUSTOM_FIELD_ID_INVALID'

        missing = client.get(base + '/sales_order/cf_nope')
        assert missing.status_code == 404
        assert missing.get_json()['error_code'] == 'RULE_CUSTOM_FIELD_MISSING'

        in_use = client.delete(base + '/sales_order/cf_cost_amount')
        assert in_use.status_code == 409
        assert in_use.get_json()['error_code'] == 'RULE_CUSTOM_FIELD_IN_USE'

        deactivated = client.post(
            base + '/sales_order/cf_cost_amount/status',
            json={'status': 'inactive'})
        assert deactivated.status_code == 200
        deleted = client.delete(base + '/sales_order/cf_cost_amount')
        assert deleted.status_code == 200
        assert deleted.get_json()['data']['deleted'] is True
    finally:
        conn.close()


def test_custom_field_api_references_and_in_use(client, tmp_path, monkeypatch):
    conn, ds = _seed(tmp_path)
    try:
        service = _patch_service(monkeypatch, ds)
        service.create_field({
            'object_id': 'sales_order',
            'field_id': 'cf_cost',
            'label': '成本',
            'data_type': 'number',
            'status': 'active',
        })
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[{'seq': 1,
                      'condition': {'field': 'cf_cost', 'op': 'ge',
                                    'value': 1000},
                      'output': {'severity': 'error', 'message': '超限',
                                 'disposition': 'block'}}])

        refs = client.get(
            '/api/v2/rules/custom-fields/sales_order/cf_cost/references')
        assert refs.status_code == 200
        data = refs.get_json()['data']
        assert data['total'] == 1
        assert data['items'][0]['code'] == 'expense_limit_check'
    finally:
        conn.close()


# --- P2 PG 兼容（批 62）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
