# -*- coding: utf-8 -*-
"""单据流 API 契约测试（路由存在性 + 视图函数行为 + 未登录 401）。"""

import pytest
from flask import Flask

from meta.api.doc_flow_api import doc_flow_bp
from meta.services.doc_flow_service import DocFlowServiceError, init_doc_flow_service


class FakeDocFlowService:
    def __init__(self):
        self.calls = []

    def list_rules(self, source_bo=None, target_bo=None):
        return {'rules': [{'rule_id': 'r1', 'source_bo': source_bo,
                           'target_bo': target_bo}], 'total': 1}

    def list_sources(self, rule_id, filters=None, include_zero_open=False,
                     page=1, page_size=20, source_item=''):
        self.calls.append(('list_sources', rule_id, filters, page, page_size))
        return {'rows': [{'source_id': '1', 'open_qty': 40}], 'total': 1,
                'page': page, 'page_size': page_size}

    def query_sources(self, rule_id, payload=None):
        self.calls.append(('query_sources', rule_id, payload))
        return {'rule_id': rule_id, 'mode': (payload or {}).get('mode', 'select'),
                'items': [{'source_id': '1', 'open_qty': 40}], 'total': 1,
                'type_mapping': {'source_doc_type': 'sales'}}

    def derive(self, payload, derived_by='', trace_id=''):
        self.calls.append(('derive', payload, derived_by))
        if payload.get('rule_id') == 'boom':
            raise DocFlowServiceError('DOC_FLOW_RULE_NOT_FOUND', '规则不存在', 404)
        return {'created': [{'target_id': 'T1'}], 'replayed': [],
                'total_edges': 1}

    def _require_rule(self, rule_id):
        if rule_id == 'boom':
            raise DocFlowServiceError('DOC_FLOW_RULE_NOT_FOUND', '规则不存在', 404)
        return {'rule_id': rule_id or 'r1',
                'source_bo': 'shipment_line',
                'target_bo': 'inventory_transaction'}

    def validate_rule_payload(self, payload):
        self.calls.append(('validate_rule_payload', payload))
        rule = payload.get('rule') or {}
        if rule.get('rule_id') == 'bad':
            return {'valid': False, 'rule_id': 'bad',
                    'issues': [{'code': 'DOC_FLOW_POOL_UNKNOWN',
                                'message': 'pool 未登记', 'field': 'pool',
                                'path': 'pool', 'severity': 'error',
                                'fix_hint': '登记池'}]}
        return {'valid': True, 'rule_id': rule.get('rule_id') or payload.get('rule_id') or 'r1',
                'issues': []}

    def simulate(self, payload):
        self.calls.append(('simulate', payload))
        if payload.get('rule_id') == 'boom':
            raise DocFlowServiceError('DOC_FLOW_RULE_NOT_FOUND', '规则不存在', 404)
        return {'rule_id': payload.get('rule_id'), 'writes': 0,
                'previews': [{'source_id': '1', 'condition': True,
                              'fields': {'item_name': 'A'}, 'warnings': []}],
                'warnings': []}

    def list_edges(self, **kwargs):
        return {'edges': [{'id': 'e1', 'quantity': 10.0}], 'total': 1}

    def trace_records(self, bo, record_id):
        self.calls.append(('trace_records', bo, record_id))
        return {'object': bo, 'root_object': bo, 'root_id': record_id,
                'upstream': {'items': [], 'total': 0},
                'downstream': {'items': [], 'total': 0},
                'expanded': False,
                'line_scope': {'object': '', 'count': 0, 'ids': []},
                'truncated': False}


@pytest.fixture()
def api_app():
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(doc_flow_bp)
    init_doc_flow_service(FakeDocFlowService())
    return app


def test_routes_registered(api_app):
    rules = {r.rule for r in api_app.url_map.iter_rules()}
    assert '/api/v2/doc-flow/rules' in rules
    assert '/api/v2/doc-flow/sources' in rules
    assert '/api/v2/doc-flow/derive' in rules
    assert '/api/v2/doc-flow/edges' in rules
    assert '/api/v2/doc-flow/trace' in rules
    assert '/api/v2/doc-flow/rules/validate' in rules
    assert '/api/v2/doc-flow/rules/simulate' in rules
    assert '/api/v2/doc-flow/sources/query' in rules
    assert '/api/v2/doc-flow/rules/<rule_id>/xml' in rules
    assert '/api/v2/doc-flow/rules/<rule_id>/copy' in rules


def test_rules_requires_login(api_app):
    resp = api_app.test_client().get('/api/v2/doc-flow/rules')
    assert resp.status_code == 401
    assert resp.get_json()


def test_rules_view_filters_by_source_bo(api_app):
    from meta.api.doc_flow_api import _rules_view
    with api_app.test_request_context('/api/v2/doc-flow/rules?source_bo=shipment'):
        body, status = _rules_view()
    assert status == 200
    assert body['success'] is True
    assert body['data']['rules'][0]['source_bo'] == 'shipment'


def test_sources_view_passes_paging(api_app):
    from meta.api.doc_flow_api import _sources_view
    with api_app.test_request_context(
            '/api/v2/doc-flow/sources?rule_id=r1&page=2&page_size=5'):
        body, status = _sources_view()
    assert status == 200
    assert body['data']['page'] == 2
    assert body['data']['page_size'] == 5


def test_derive_view_requires_rule_id(api_app):
    from meta.api.doc_flow_api import _derive_view
    with api_app.test_request_context('/api/v2/doc-flow/derive', method='POST',
                                      json={'sources': []}):
        body, status = _derive_view()
    assert status == 400
    assert body['code'] == 'DOC_FLOW_QTY_INVALID'


def test_derive_view_maps_service_error(api_app):
    from meta.api.doc_flow_api import _derive_view
    with api_app.test_request_context('/api/v2/doc-flow/derive', method='POST',
                                      json={'rule_id': 'boom', 'sources': []}):
        resp, status = _derive_view()
    assert status == 404
    assert resp['code'] == 'DOC_FLOW_RULE_NOT_FOUND'


def test_edges_view_requires_a_filter(api_app):
    from meta.api.doc_flow_api import _edges_view
    with api_app.test_request_context('/api/v2/doc-flow/edges'):
        body, status = _edges_view()
    assert status == 400
    assert body['code'] == 'DOC_FLOW_EDGE_FILTER_REQUIRED'


def test_trace_view_requires_bo_and_id(api_app):
    from meta.api.doc_flow_api import _trace_view
    with api_app.test_request_context('/api/v2/doc-flow/trace?bo=vendor_invoice'):
        body, status = _trace_view()
    assert status == 400
    assert body['code'] == 'DOC_FLOW_TRACE_ARGS_REQUIRED'


def test_trace_view_passes_args(api_app):
    from meta.api.doc_flow_api import _trace_view
    with api_app.test_request_context(
            '/api/v2/doc-flow/trace?bo=vendor_invoice&id=VI-1'):
        body, status = _trace_view()
    assert status == 200
    assert body['success'] is True
    assert body['data']['root_id'] == 'VI-1'
    assert body['data']['expanded'] is False


def test_validate_rule_view_ok_and_invalid(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/validate', method='POST',
            json={'rule': {'rule_id': 'r1', 'source_bo': 'shipment_line'}}):
        body, status = api._validate_rule_view()
    assert status == 200 and body['data']['valid'] is True

    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/validate', method='POST',
            json={'rule': {'rule_id': 'bad', 'source_bo': 'shipment_line'}}):
        body, status = api._validate_rule_view()
    assert status == 400
    assert body['code'] == 'DOC_FLOW_RULE_INVALID'
    assert body['data']['issues'][0]['code'] == 'DOC_FLOW_POOL_UNKNOWN'


def test_validate_rule_view_forbidden(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    monkeypatch.setattr(
        api, '_forbidden',
        lambda bo: api._fail('DOC_FLOW_FORBIDDEN', 'forbidden', 403),
    )
    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/validate', method='POST',
            json={'rule': {'rule_id': 'r1', 'source_bo': 'shipment_line'}}):
        body, status = api._validate_rule_view()
    assert status == 403 and body['code'] == 'DOC_FLOW_FORBIDDEN'


def test_simulate_rule_view_zero_write_and_errors(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/simulate', method='POST',
            json={'rule_id': 'r1', 'sources': [{'source_id': '1'}]}):
        body, status = api._simulate_rule_view()
    assert status == 200
    assert body['data']['writes'] == 0
    assert body['data']['previews'][0]['fields']['item_name'] == 'A'

    with api_app.test_request_context(
            '/api/v2/doc-flow/rules/simulate', method='POST',
            json={'rule_id': 'boom', 'sources': []}):
        body, status = api._simulate_rule_view()
    assert status == 404 and body['code'] == 'DOC_FLOW_RULE_NOT_FOUND'


# ----------------------------------------------------------------------
# L25 S4 管理 API / 权限
# ----------------------------------------------------------------------
class FakeAdminService:
    def __init__(self):
        self.calls = []

    def save_draft(self, rule, **kwargs):
        self.calls.append(('save_draft', rule, kwargs))
        return {'rule_id': rule.get('rule_id'), 'version_no': 1,
                'status': 'draft'}

    def update_draft(self, rule_id, rule, **kwargs):
        self.calls.append(('update_draft', rule_id, rule, kwargs))
        return {'rule_id': rule_id, 'version_no': 2, 'status': 'draft'}

    def publish(self, rule_id, **kwargs):
        self.calls.append(('publish', rule_id, kwargs))
        if rule_id == 'conflict':
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_VERSION_CONFLICT', '版本冲突', 409)
        return {'rule_id': rule_id, 'status': 'active', 'version_no': 1}

    def deprecate(self, rule_id, **kwargs):
        self.calls.append(('deprecate', rule_id, kwargs))
        return {'rule_id': rule_id, 'status': 'deprecated'}

    def rollback(self, rule_id, version_no, **kwargs):
        self.calls.append(('rollback', rule_id, version_no, kwargs))
        return {'rule_id': rule_id, 'version_no': version_no + 1}

    def list_revisions(self, rule_id, **kwargs):
        self.calls.append(('list_revisions', rule_id, kwargs))
        return {'rule_id': rule_id, 'revisions': [], 'total': 0}

    def get_revision(self, rule_id, version_no):
        return {'rule_id': rule_id, 'version_no': 1, 'snapshot': {}}

    def diff(self, rule_id, from_version, to_version):
        return {'rule_id': rule_id, 'changes': [], 'total': 0}

    def get_detail(self, rule_id, **kwargs):
        return {'rule': {'rule_id': rule_id, 'source_bo': 'shipment_line',
                         'target_bo': 'inventory_transaction'},
                'source': 'platform', 'version_no': 1, 'status': 'active'}

    def export_rule_xml(self, rule_id, version_no=None, **kwargs):
        self.calls.append(('export_rule_xml', rule_id, version_no))
        return ('<docFlowRule ruleId="%s" version="1">'
                '<pool>inventory_issue</pool></docFlowRule>' % rule_id)

    def diff_baseline(self, rule_id, **kwargs):
        self.calls.append(('diff_baseline', rule_id, kwargs))
        return {'rule_id': rule_id, 'stale': True,
                'changes': [{'field': 'split_key', 'before': [], 'after': ['x']}],
                'total': 1}

    def copy_draft(self, rule_id, **kwargs):
        self.calls.append(('copy_draft', rule_id, kwargs))
        return {'rule_id': kwargs.get('new_rule_id') or rule_id,
                'version_no': 1, 'status': 'draft',
                'copied_from': rule_id}

    def list_lookups(self, **kwargs):
        return {'items': [{'lookup_code': 'unit'}], 'total': 1}

    def get_lookup(self, code, **kwargs):
        return {'lookup_code': code, 'items': [], 'values': {}}

    def replace_lookup(self, code, rows, **kwargs):
        self.calls.append(('replace_lookup', code, rows, kwargs))
        return {'lookup_code': code, 'written': len(rows or [])}

    def delete_lookup(self, code, **kwargs):
        self.calls.append(('delete_lookup', code, kwargs))
        return {'lookup_code': code, 'deleted': 2, 'effective': {}}


@pytest.fixture()
def admin_api(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    fake = FakeAdminService()
    monkeypatch.setattr(api, '_admin_service', lambda: fake)
    monkeypatch.setattr(api, 'current_user_info', lambda: None)
    return api_app, api, fake


def test_s4_routes_registered(api_app):
    rules = {(r.rule, tuple(sorted(r.methods - {'HEAD', 'OPTIONS'})))
             for r in api_app.url_map.iter_rules()}
    assert ('/api/v2/doc-flow/rules', ('POST',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>', ('GET',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>', ('PUT',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/publish', ('POST',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/deprecate', ('POST',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/rollback', ('POST',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/revisions', ('GET',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/xml', ('GET',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/copy', ('POST',)) in rules
    assert ('/api/v2/doc-flow/rules/<rule_id>/baseline-diff', ('GET',)) in rules
    assert ('/api/v2/doc-flow/lookups', ('GET',)) in rules
    assert ('/api/v2/doc-flow/lookups/<lookup_code>', ('PUT',)) in rules
    assert ('/api/v2/doc-flow/lookups/<lookup_code>', ('DELETE',)) in rules


def test_s4_create_update_publish_rollback_views(admin_api, monkeypatch):
    app, api, fake = admin_api
    with app.test_request_context(
            '/api/v2/doc-flow/rules', method='POST',
            json={'rule': {'rule_id': 'r1', 'source_bo': 'shipment_line'}}):
        body, status = api._create_rule_view()
    assert status == 200 and body['data']['status'] == 'draft'
    assert fake.calls[-1][0] == 'save_draft'

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1', method='PUT',
            json={'rule': {'rule_id': 'r1'}, 'expected_version': 1}):
        body, status = api._update_rule_view('r1')
    assert status == 200
    assert fake.calls[-1][0] == 'update_draft'
    assert fake.calls[-1][3]['expected_version'] == 1

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1/publish', method='POST',
            json={'expected_version': 2}):
        body, status = api._publish_rule_view('r1')
    assert status == 200 and body['data']['status'] == 'active'
    assert fake.calls[-1][2]['expected_version'] == 2

    with app.test_request_context(
            '/api/v2/doc-flow/rules/conflict/publish', method='POST',
            json={}):
        body, status = api._publish_rule_view('conflict')
    assert status == 409
    assert body['code'] == 'DOC_FLOW_RULE_VERSION_CONFLICT'

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1/rollback', method='POST',
            json={'version_no': 1}):
        body, status = api._rollback_rule_view('r1')
    assert status == 200
    assert fake.calls[-1][2] == 1

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1/deprecate', method='POST', json={}):
        body, status = api._deprecate_rule_view('r1')
    assert status == 200 and body['data']['status'] == 'deprecated'


def test_s7_sources_query_view_and_forbidden(api_app, monkeypatch):
    from meta.api import doc_flow_api as api
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    with api_app.test_request_context(
            '/api/v2/doc-flow/sources/query', method='POST',
            json={'rule_id': 'r1', 'mode': 'append',
                  'filters': {'source_doc_type': 'sales'}}):
        body, status = api._sources_query_view()
    assert status == 200
    assert body['data']['mode'] == 'append'
    assert body['data']['items'][0]['source_id'] == '1'
    monkeypatch.setattr(
        api, '_forbidden',
        lambda bo: api._fail('DOC_FLOW_FORBIDDEN', 'forbidden', 403))
    with api_app.test_request_context(
            '/api/v2/doc-flow/sources/query', method='POST',
            json={'rule_id': 'r1', 'mode': 'select'}):
        body, status = api._sources_query_view()
    assert status == 403 and body['code'] == 'DOC_FLOW_FORBIDDEN'


def test_s7_rule_xml_and_copy_views(admin_api):
    app, api, fake = admin_api
    with app.test_request_context('/api/v2/doc-flow/rules/r1/xml?version=2'):
        response = api._rule_xml_view('r1')
    assert response.status_code == 200
    assert 'application/xml' in response.headers['Content-Type']
    assert 'docFlowRule' in response.get_data(as_text=True)
    assert fake.calls[-1] == ('export_rule_xml', 'r1', 2)

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1/copy', method='POST',
            json={'new_rule_id': 'r1_copy', 'source_version_no': 1}):
        body, status = api._rule_copy_view('r1')
    assert status == 200
    assert body['data']['rule_id'] == 'r1_copy'
    assert body['data']['status'] == 'draft'
    assert fake.calls[-1][2]['new_rule_id'] == 'r1_copy'
    assert fake.calls[-1][2]['source_version_no'] == 1

    with app.test_request_context('/api/v2/doc-flow/rules/r1/baseline-diff'):
        body, status = api._rule_baseline_diff_view('r1')
    assert status == 200 and body['data']['stale'] is True
    assert fake.calls[-1][0] == 'diff_baseline'


def test_s4_detail_revisions_and_lookup_views(admin_api):
    app, api, fake = admin_api
    with app.test_request_context('/api/v2/doc-flow/rules/r1'):
        body, status = api._rule_detail_view('r1')
    assert status == 200 and body['data']['source'] == 'platform'

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1/revisions?include_snapshot=1'):
        body, status = api._rule_revisions_view('r1')
    assert status == 200
    assert fake.calls[-1][0] == 'list_revisions'
    assert fake.calls[-1][2]['include_snapshot'] is True

    with app.test_request_context(
            '/api/v2/doc-flow/rules/r1/revisions/1'):
        body, status = api._rule_revision_detail_view('r1', 1)
    assert status == 200 and body['data']['version_no'] == 1

    with app.test_request_context(
            '/api/v2/doc-flow/lookups?effective=1'):
        body, status = api._lookups_view()
    assert status == 200

    with app.test_request_context(
            '/api/v2/doc-flow/lookups/unit', method='PUT',
            json={'rows': [{'source_value': 'kg', 'target_value': 'KG'}]}):
        body, status = api._lookup_replace_view('unit')
    assert status == 200 and body['data']['written'] == 1

    with app.test_request_context(
            '/api/v2/doc-flow/lookups/unit', method='DELETE'):
        body, status = api._lookup_delete_view('unit')
    assert status == 200 and body['data']['deleted'] == 2


def test_s4_manage_permission_denied(admin_api, monkeypatch):
    app, api, fake = admin_api
    monkeypatch.setattr(
        api, 'current_user_info',
        lambda: {'user_id': 9, 'username': 'reader', 'permissions': []})
    with app.test_request_context(
            '/api/v2/doc-flow/rules', method='POST',
            json={'rule': {'rule_id': 'r1'}}):
        body, status = api._create_rule_view()
    assert status == 403
    assert body['code'] == 'DOC_FLOW_FORBIDDEN'
    assert not fake.calls


def test_s4_derive_target_create_permission_denied(admin_api, monkeypatch):
    app, api, fake = admin_api
    monkeypatch.setattr(
        api, 'current_user_info',
        lambda: {'user_id': 9, 'username': 'reader', 'permissions': []})
    monkeypatch.setattr(api, '_forbidden', lambda *a, **kw: None)
    with app.test_request_context(
            '/api/v2/doc-flow/derive', method='POST',
            json={'rule_id': 'r1', 'sources': [{'source_id': '1'}]}):
        body, status = api._derive_view()
    assert status == 403
    assert body['code'] == 'DOC_FLOW_FORBIDDEN'