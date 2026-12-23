# -*- coding: utf-8 -*-
"""M10c 规则运营 API 测试（场景 / CSV / where-used / diff 路由与真实服务接线）。"""
from __future__ import annotations

import pytest

from meta.services.rule_ops_service import RuleOpsService
from meta.tests.factories.rule_ops_factory import (
    init_rule_ops_db,
    insert_custom_field,
    insert_decision_table,
    make_sqlite_data_source,
    status_counts,
)

VALID_OUTPUT = {
    'severity': 'error', 'message': '超过限额',
    'disposition': 'block', 'code': 'LIMIT_EXCEEDED',
}


def _entry(seq, condition, output=None):
    return {'seq': seq, 'condition': condition,
            'output': output if output is not None else VALID_OUTPUT}


def _seed(tmp_path):
    db_path = tmp_path / 'ops_api.db'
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
    service = RuleOpsService(ds, tenant_id=1, actor='api_tester')
    monkeypatch.setattr(api_module, '_rule_ops_service', lambda: service)
    return service


def test_rule_ops_api_scenario_csv_flow(client, tmp_path, monkeypatch):
    conn, ds = _seed(tmp_path)
    try:
        insert_custom_field(conn)
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 1000})])
        _patch_service(monkeypatch, ds)
        base = '/api/v2/rules/ops/decision-tables/expense_limit_check'

        saved = client.post(
            base + '/scenarios', json={'name': '超限', 'record': {'cf_cost': 1200}})
        assert saved.status_code == 200
        case_id = saved.get_json()['data']['case_id']
        listed = client.get(base + '/scenarios')
        assert listed.status_code == 200
        assert listed.get_json()['data']['total'] == 1

        run = client.post(base + '/scenarios/run', json={'case_id': case_id})
        assert run.status_code == 200
        assert run.get_json()['data']['decision'] == 'blocked'

        exported = client.get(base + '/csv/export')
        assert exported.status_code == 200
        export_data = exported.get_json()['data']
        assert export_data['entry_count'] == 1
        csv_text = export_data['csv'].replace('LIMIT_EXCEEDED', 'BIG_LIMIT')

        preview = client.post(base + '/csv/import', json={
            'csv': csv_text, 'dry_run': True})
        assert preview.status_code == 200
        assert preview.get_json()['data']['written'] is False

        written = client.post(base + '/csv/import', json={'csv': csv_text})
        assert written.status_code == 200
        assert written.get_json()['data']['written'] is True
        assert status_counts(conn, 'expense_limit_check') == {
            'active': 1, 'draft': 1}

        bad = client.post(base + '/csv/import', json={
            'csv': csv_text.replace('cf_cost', 'unknown_fact')})
        assert bad.status_code == 400
        bad_body = bad.get_json()
        assert bad_body['success'] is False
        assert bad_body['error_code'] == 'RULE_OPS_VALIDATION_FAILED'
        assert bad_body['details']['errors']

        deleted = client.delete(base + '/scenarios/' + case_id)
        assert deleted.status_code == 200
        assert client.get(base + '/scenarios').get_json()['data']['total'] == 0
    finally:
        conn.close()


def test_rule_ops_api_where_used_diff_and_errors(client, tmp_path, monkeypatch):
    conn, ds = _seed(tmp_path)
    try:
        insert_custom_field(conn)
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 1000})])
        insert_decision_table(
            conn, table_id=2, status='draft', version='v2',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 2000})])
        _patch_service(monkeypatch, ds)

        impact = client.get(
            '/api/v2/rules/ops/where-used'
            '?target_type=custom_field&target_key=sales_order.cf_cost')
        assert impact.status_code == 200
        impact_data = impact.get_json()['data']
        assert impact_data['total'] == 2
        assert impact_data['blocked'] is True

        invalid = client.get(
            '/api/v2/rules/ops/where-used?target_type=unknown&target_key=x')
        assert invalid.status_code == 400
        assert invalid.get_json()['error_code'] == 'RULE_OPS_TARGET_INVALID'

        diff = client.get(
            '/api/v2/rules/ops/decision-tables/expense_limit_check/diff')
        assert diff.status_code == 200
        diff_data = diff.get_json()['data']
        assert diff_data['same'] is False
        assert diff_data['entries']['modified']

        bundle = client.post('/api/v2/rules/ops/bundles/diff', json={
            'before': {'decision_tables': [{'code': 'a'}]},
            'after': {'decision_tables': [{'code': 'b'}]}})
        assert bundle.status_code == 200
        assert bundle.get_json()['data']['same'] is False

        missing = client.get(
            '/api/v2/rules/ops/decision-tables/no_such_table/csv/export')
        assert missing.status_code == 404
        assert missing.get_json()['error_code'] == 'RULE_OPS_NOT_FOUND'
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
