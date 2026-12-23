# -*- coding: utf-8 -*-
"""[S9-5 U1] 工作台只读契约 API 测试（effective 路由 / 错误体 / 权限投影）。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api.doc_flow_api import doc_flow_bp
from meta.services.doc_flow_service import DocFlowServiceError, init_doc_flow_service


class FakeWorkbenchService:
    def __init__(self):
        self.calls = []

    def list_effective_rules(self, source_bo=None, target_bo=None,
                             *, permissions_for=None):
        self.calls.append(('list_effective_rules', source_bo, target_bo))
        rule = {'rule_id': 'r1', 'source_bo': source_bo or 's1',
                'target_bo': target_bo or 't1', 'target_line_bo': 'tl1'}
        perms = permissions_for(rule) if callable(permissions_for) else None
        return {'rules': [{
            'rule_id': 'r1', 'effective_source': 'derived',
            'derived_capabilities': {'append_supported': True},
            'rule_permissions': perms or {},
        }], 'total': 1}

    def _require_rule(self, rule_id):
        self.calls.append(('_require_rule', rule_id))
        return {'rule_id': rule_id, 'source_bo': 's1', 'target_bo': 't1'}

    def query_sources(self, rule_id, payload=None):
        self.calls.append(('query_sources', rule_id, payload))
        return {'rule_id': rule_id, 'mode': (payload or {}).get('mode'),
                'items': [{'source_id': '1', 'eligible': True,
                           'blocked_reason': '', 'already_linked': False,
                           'remaining': 40}],
                'columns': [{'field': 'item_name', 'label': '物料A'}],
                'total': 1}

    def simulate(self, payload):
        self.calls.append(('simulate', payload))
        if payload.get('rule_id') == 'bad-override':
            raise DocFlowServiceError(
                'DOC_FLOW_GROUP_OVERRIDE_INVALID', '分组覆盖参数非法', 400,
                details={
                    'group_key': '{"order_no":"SO-1"}', 'row': 0,
                    'field': 'delivery_no',
                    'issues': [{'path': 'group_overrides[0].head.delivery_no',
                                'code': 'DOC_FLOW_GROUP_OVERRIDE_INVALID'}],
                })
        return {'rule_id': payload.get('rule_id'), 'writes': 0,
                'groups': [], 'summary': {'writes': 0}}

    def derive(self, payload, derived_by='', trace_id=''):
        self.calls.append(('derive', payload, derived_by))
        if payload.get('rule_id') == 'bad-derive':
            raise DocFlowServiceError(
                'DOC_FLOW_GROUP_OVERRIDE_INVALID', '分组覆盖参数非法', 400,
                details={
                    'group_key': '{"order_no":"SO-1"}', 'row': 0,
                    'field': 'qty',
                    'issues': [{'path': 'group_overrides[0].head.qty',
                                'code': 'DOC_FLOW_GROUP_OVERRIDE_INVALID'}],
                })
        return {'target': {'bo': 't1', 'ids': [1]},
                'created': [], 'replayed': [],
                'totals': {'requested': 1, 'written': 1, 'replayed': 0}}


@pytest.fixture()
def api_app():
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(doc_flow_bp)
    init_doc_flow_service(FakeWorkbenchService())
    return app


def test_workbench_routes_registered(api_app):
    rules = {r.rule for r in api_app.url_map.iter_rules()}
    assert '/api/v2/doc-flow/rules/effective' in rules
    assert '/api/v2/doc-flow/capabilities' in rules


def test_capabilities_requires_login(api_app):
    assert api_app.test_client().get(
        '/api/v2/doc-flow/capabilities').status_code == 401


def test_capabilities_adjust_write_uses_rules_and_permissions(api_app, monkeypatch):
    from meta.api import doc_flow_api as api

    class _Decision:
        def __init__(self, allowed):
            self.allowed = allowed

    class _Svc:
        def list_effective_rules(self, *, permissions_for=None, **kwargs):
            rules = [
                {'rule_id': 'r-red', 'edge_kind': 'red_ink',
                 'source_bo': 'sales_order', 'target_bo': 'red_doc',
                 'target_line_bo': '', 'rule_permissions': {
                     'source_read': True, 'target_create': True,
                     'target_update': True, 'append': False}},
                {'rule_id': 'r-cnt', 'edge_kind': 'counter',
                 'source_bo': 'sales_order_line', 'target_bo': 'red_doc',
                 'target_line_bo': 'red_doc_line', 'rule_permissions': {
                     'source_read': True, 'target_create': True,
                     'target_update': True, 'append': True}},
                {'rule_id': 'r-normal', 'edge_kind': 'normal',
                 'source_bo': 'sales_order', 'target_bo': 'outbound',
                 'rule_permissions': {'source_read': True, 'target_create': True}},
                {'rule_id': 'r-other', 'edge_kind': 'red_ink',
                 'source_bo': 'purchase_order', 'target_bo': 'red_doc',
                 'rule_permissions': {'source_read': True, 'target_create': True}},
                {'rule_id': 'r-denied', 'edge_kind': 'red_ink',
                 'source_bo': 'sales_order', 'target_bo': 'red_doc',
                 'rule_permissions': {'source_read': False, 'target_create': True}},
            ]
            return {'rules': rules, 'total': len(rules)}

    monkeypatch.setattr(api, 'get_doc_flow_service', lambda: _Svc())
    monkeypatch.setattr(api, '_forbidden', lambda bo: None)
    monkeypatch.setattr(api, 'current_user_info', lambda: {'id': 1})
    decisions = {'crud_create': True, 'crud_update': True}
    monkeypatch.setattr(
        api, 'evaluate', lambda user, bo, action: _Decision(decisions[action]))
    app = api_app
    with app.test_request_context('/api/v2/doc-flow/capabilities?bo=sales_order&id=9'):
        body, status = api._capabilities_view()
    assert status == 200
    data = body['data']
    assert data['adjust_write'] is True
    assert data['bo'] == 'sales_order' and data['id'] == '9'
    assert data['allowed_rule_ids'] == ['r-red', 'r-cnt']
    assert data['allowed_edge_kinds'] == ['counter', 'red_ink']
    assert [r['rule_id'] for r in data['blocked_rules']] == ['r-denied']
    assert '源单读取权限' in data['blocked_reason'] or data['blocked_reason'] == ''
    # 跨边界 Phase 0：枚举来自元数据单点真源，collab 写能力占位关闭
    assert 'collab' in data['non_quantity_edge_kinds']
    assert 'collab' not in data['quantity_fact_edge_kinds']
    assert data['external_flow_direction'] == 'external'
    assert data['unknown_flow_direction'] == 'unknown'
    assert data['collab'] == {'enabled': False}
    assert data['sync_state_legend'] == [{'value': 'unknown', 'label': '未知'}]

    # 目标行创建权限缺失 → r-cnt 阻断，仅 r-red 可用
    decisions['crud_create'] = True
    calls = []

    def evaluate_line(user, bo, action):
        calls.append((bo, action))
        if bo == 'red_doc_line':
            return _Decision(False)
        return _Decision(decisions[action])
    monkeypatch.setattr(api, 'evaluate', evaluate_line)
    with app.test_request_context('/api/v2/doc-flow/capabilities?bo=sales_order'):
        body, status = api._capabilities_view()
    assert status == 200
    assert body['data']['allowed_rule_ids'] == ['r-red']
    assert [r['rule_id'] for r in body['data']['blocked_rules']] == ['r-cnt', 'r-denied']
    assert '目标行创建权限' in body['data']['blocked_rules'][0]['reason']

    # 无匹配调整规则/无读权限 → fail-closed 并给 blocked_reason
    with app.test_request_context('/api/v2/doc-flow/capabilities?bo=unknown_bo'):
        body, status = api._capabilities_view()
    assert status == 200
    assert body['data']['adjust_write'] is False
    assert '未配置' in body['data']['blocked_reason']
    monkeypatch.setattr(api, '_forbidden', lambda bo: (
        {'success': False, 'code': 'DOC_FLOW_FORBIDDEN'}, 403))
    with app.test_request_context('/api/v2/doc-flow/capabilities?bo=sales_order'):
        body, status = api._capabilities_view()
    assert status == 403


def test_effective_rules_requires_login(api_app):
    assert api_app.test_client().get(
        '/api/v2/doc-flow/rules/effective').status_code == 401


def test_effective_rules_view_filters_and_permissions(api_app):
    from meta.api import doc_flow_api as api
    service = api.get_doc_flow_service()
    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/effective?source_bo=s1&target_bo=t1'):
        body, status = api._rules_effective_view()
    assert status == 200
    assert service.calls[-1] == ('list_effective_rules', 's1', 't1')
    rule = body['data']['rules'][0]
    assert rule['effective_source'] == 'derived'
    assert set(rule['rule_permissions']) == {
        'source_read', 'target_create', 'target_update', 'append',
    }
    assert rule['rule_permissions']['source_read'] is True


def test_rule_permissions_projection(api_app, monkeypatch):
    from meta.api import doc_flow_api as api

    class _Decision:
        def __init__(self, allowed):
            self.allowed = allowed

    monkeypatch.setattr(api, 'check_generic_read_permission', lambda bo: None)
    monkeypatch.setattr(api, 'current_user_info', lambda: {'id': 1})
    decisions = {'crud_create': True, 'crud_update': False}
    monkeypatch.setattr(
        api, 'evaluate',
        lambda user, bo, action: _Decision(decisions[action]))
    perms = api._rule_permissions_for({
        'source_bo': 's1', 'target_bo': 't1', 'target_line_bo': 'tl1'})
    assert perms == {
        'source_read': True, 'target_create': True,
        'target_update': False, 'append': False,
    }
    single = api._rule_permissions_for({
        'source_bo': '', 'target_bo': 't1', 'target_line_bo': ''})
    assert single['source_read'] is False
    assert single['append'] is False


def test_query_sources_view_passes_target_context(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    service = api.get_doc_flow_service()
    payload = {'rule_id': 'r1', 'mode': 'append', 'target_bo': 't1',
               'target_id': '9',
               'head_context': {'target_doc_type': 'delivery'}}
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    with api_app.test_request_context(
            '/api/v2/doc-flow/sources/query', method='POST', json=payload):
        body, status = api._sources_query_view()
    assert status == 200
    sent = service.calls[-1]
    assert sent[0] == 'query_sources' and sent[1] == 'r1'
    assert sent[2]['target_id'] == '9'
    assert sent[2]['head_context']['target_doc_type'] == 'delivery'
    assert body['data']['columns'] == [
        {'field': 'item_name', 'label': '物料A'}]
    assert body['data']['items'][0]['eligible'] is True


def test_error_response_includes_fix_hint_and_details(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    from meta.core.error_fix_hints import FIX_HINTS
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    monkeypatch.setattr(api, '_forbidden_action', lambda *a, **kw: None)
    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/simulate', method='POST',
            json={'rule_id': 'bad-override',
                  'group_overrides': [{'group_key': 'g', 'head': {}}]}):
        body, status = api._simulate_rule_view()
    assert status == 400
    assert body['success'] is False
    assert body['code'] == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert body['message'] == '分组覆盖参数非法'
    assert body['fix_hint'] == FIX_HINTS[
        'DOC_FLOW_GROUP_OVERRIDE_INVALID']['fix_hint']
    assert body['details']['group_key'] == '{"order_no":"SO-1"}'
    assert body['details']['row'] == 0
    assert body['details']['field'] == 'delivery_no'
    assert body['details']['issues']

    # 未在 details 中显式给 fix_hint 的普通错误也自动补齐
    deny = DocFlowServiceError(
        'DOC_FLOW_APPEND_UNSUPPORTED', '当前规则不支持追加模式', 409)
    monkeypatch.setattr(api.get_doc_flow_service(), 'simulate',
                        lambda payload: (_ for _ in ()).throw(deny))
    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/simulate', method='POST',
            json={'rule_id': 'r1'}):
        body2, status2 = api._simulate_rule_view()
    assert status2 == 409
    assert body2['fix_hint'] == FIX_HINTS[
        'DOC_FLOW_APPEND_UNSUPPORTED']['fix_hint']
    assert body2['details'] == {}


def test_derive_view_injects_server_actor_and_preserves_details(
        api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    service = api.get_doc_flow_service()
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    monkeypatch.setattr(api, '_forbidden_action', lambda *a, **kw: None)
    monkeypatch.setattr(api, 'get_trace_id', lambda: 'trace-1')
    monkeypatch.setattr(api, 'current_user_info',
                        lambda: {'username': 'alice', 'id': 7})
    with api_app.test_request_context(
            '/api/v2/doc-flow/derive', method='POST',
            json={'rule_id': 'r1',
                  'sources': [{'source_id': 1, 'quantity': 1}]}):
        body, status = api._derive_view()
    assert status == 200
    assert body['success'] is True
    sent = service.calls[-1]
    assert sent[0] == 'derive' and sent[2] == 'alice'

    # 无认证用户信息 → 服务端固定兜底执行者
    monkeypatch.setattr(api, 'current_user_info', lambda: None)
    with api_app.test_request_context(
            '/api/v2/doc-flow/derive', method='POST',
            json={'rule_id': 'r1', 'sources': []}):
        body2, status2 = api._derive_view()
    assert status2 == 200
    assert service.calls[-1][2] == 'doc_flow_api'

    # 错误 details 保留 group_key / row / field（供前端定位失败项）
    with api_app.test_request_context(
            '/api/v2/doc-flow/derive', method='POST',
            json={'rule_id': 'bad-derive', 'sources': []}):
        body3, status3 = api._derive_view()
    assert status3 == 400
    assert body3['code'] == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert body3['details']['group_key'] == '{"order_no":"SO-1"}'
    assert body3['details']['row'] == 0
    assert body3['details']['field'] == 'qty'

# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
