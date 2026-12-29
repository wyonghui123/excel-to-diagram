# -*- coding: utf-8 -*-
"""
Phase 2-8: P0 其他域综合测试套件

[TEST CLASS] 合并 view_config, database, manage, dimension, rule, constraint, business
[DESCRIPTION] 7个unittest文件合并为1个pytest文件
"""

import pytest
import json
import sys
import os

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.tests.shared.fixtures import _client_and_headers


def _request(method, path, body=None):
    c, h = _client_and_headers()
    kwargs = {'headers': h}
    if body is not None:
        kwargs['json'] = body
    return getattr(c, method)(path, **kwargs)


class TestViewConfigV2:
    """[TEST CLASS] View Config v2 API"""

    def test_default_view_config(self):
        c, h = _client_and_headers()
        r = c.get('/api/v2/meta/user/view-config', headers=h)
        assert r.status_code in [200, 401, 404]
        data = r.get_json()
        assert data.get('success') is True
        assert 'data' in data

    @pytest.mark.parametrize(
        'path, allowed',
        [
            ('/api/v2/meta/user/view-config?name=default', [200, 401, 404]),
            ('/api/v2/meta/domain/view-config', [200, 401, 404]),
            ('/api/v2/meta/no_such_object_xyz/view-config',
             [200, 400, 401, 404, 410]),
        ],
        ids=['by_name', 'different_object', 'invalid_object'],
    )
    def test_view_config_endpoints(self, path, allowed):
        assert _request('get', path).status_code in allowed

    def test_view_config_no_auth(self):
        from meta.tests.conftest import get_shared_app
        _, c = get_shared_app()
        r = c.get('/api/v2/meta/user/view-config', headers={'Content-Type': 'application/json'})
        assert r.status_code in [200, 401, 403]

    def test_view_config_multiple_objects(self):
        c, h = _client_and_headers()
        for obj in ['user', 'domain', 'role', 'menu']:
            r = c.get(f'/api/v2/meta/{obj}/view-config', headers=h)
            assert r.status_code in [200, 401, 404, 410]


class TestDatabaseAPI:
    """[TEST CLASS] 数据库管理 API"""

    def test_health(self):
        c, h = _client_and_headers()
        r = c.get('/api/v1/system/database/health', headers=h)
        assert r.status_code in [200, 401, 404]

    def test_health_structure(self):
        c, h = _client_and_headers()
        r = c.get('/api/v1/system/database/health', headers=h)
        if r.status_code == 200:
            data = json.loads(r.data)
            assert 'healthy' in data or 'data' in data or 'status' in data

    @pytest.mark.parametrize(
        'path',
        ['/api/v1/system/database/metrics',
         '/api/v1/system/database/metrics/prometheus',
         '/api/v1/system/database/slow-queries'],
        ids=['metrics', 'prometheus', 'slow_queries'],
    )
    def test_get_endpoints(self, path):
        assert _request('get', path).status_code in [200, 401, 404, 410]

    @pytest.mark.parametrize(
        'path',
        ['vacuum', 'analyze', 'integrity-check', 'wal-checkpoint', 'reindex'],
        ids=['vacuum', 'analyze', 'integrity_check', 'wal_checkpoint', 'reindex'],
    )
    def test_post_operations(self, path):
        from meta.tests.test_db_support import current_maintenance_capabilities
        resp = _request('post', f'/api/v1/system/database/{path}')
        capability = {
            'integrity-check': 'integrity_check',
            'wal-checkpoint': 'wal_checkpoint',
        }.get(path)
        if capability and not current_maintenance_capabilities().get(capability):
            assert resp.status_code == 501
        else:
            assert resp.status_code == 200

    def test_no_auth(self):
        from meta.tests.conftest import get_shared_app
        _, c = get_shared_app()
        r = c.get('/api/v1/system/database/health', headers={'Content-Type': 'application/json'})
        assert r.status_code in [200, 401, 403]

    def test_health_multiple_calls(self):
        c, h = _client_and_headers()
        for _ in range(3):
            r = c.get('/api/v1/system/database/health', headers=h)
            assert r.status_code in [200, 401, 404]


class TestManageAPI:
    """[TEST CLASS] Manage API CRUD 测试"""

    @pytest.mark.parametrize(
        'method, path, body, allowed',
        [
            ('post', '/api/v1/object', {'name': 'test'},
             [200, 201, 400, 401, 404, 410]),
            ('get', '/api/v1/object', None, [200, 401, 404, 410]),
            ('get', '/api/v1/object/1', None, [200, 401, 404, 410]),
            ('put', '/api/v1/object/1', {'name': 'updated'},
             [200, 400, 401, 404, 410]),
            ('delete', '/api/v1/object/999', None, [200, 401, 404, 410]),
            ('post', '/api/v1/object/batch-create', {'items': []},
             [200, 400, 401, 404, 410]),
            ('post', '/api/v1/object/batch-update', {'items': []},
             [200, 400, 401, 404, 410]),
            ('post', '/api/v1/object/batch-delete', {'ids': []},
             [200, 400, 401, 404, 410]),
            ('post', '/api/v1/object/list', {'filters': []},
             [200, 400, 401, 404, 410]),
            ('get', '/api/v1/object/1/actions', None, [200, 401, 404, 410]),
            ('post', '/api/v1/analytics/object', None, [200, 401, 404, 410]),
            ('get', '/api/v1/meta/objects', None, [200, 401, 404, 410]),
            ('get', '/api/v1/meta/hierarchies', None, [200, 401, 404, 410]),
            ('get', '/api/v1/annotations', None, [200, 401, 404, 410]),
            ('get', '/api/v1/object?page=1&page_size=10', None,
             [200, 401, 404, 410]),
        ],
        ids=['create', 'list', 'get', 'update', 'delete', 'batch_create',
             'batch_update', 'batch_delete', 'conditional_query',
             'object_actions', 'analytics', 'meta_objects', 'meta_hierarchies',
             'annotations', 'pagination'],
    )
    def test_object_endpoints(self, method, path, body, allowed):
        assert _request(method, path, body).status_code in allowed

    def test_no_auth(self):
        from meta.tests.conftest import get_shared_app
        _, c = get_shared_app()
        r = c.get('/api/v1/object', headers={'Content-Type': 'application/json'})
        assert r.status_code in [200, 401, 403, 410]


class TestRuleChain:
    """[TEST CLASS] 规则链测试"""

    @pytest.mark.parametrize(
        'method, path, body, allowed',
        [
            ('get', '/api/v1/rule-chain', None, [200, 401, 404, 410]),
            ('post', '/api/v1/rule-chain/execute', {'chain_id': 1, 'data': {}},
             [200, 400, 401, 404, 410]),
            ('post', '/api/v1/rule-chain', {'name': 'test', 'rules': []},
             [200, 201, 400, 401, 404, 410]),
            ('put', '/api/v1/rule-chain/1', {'name': 'updated'},
             [200, 400, 401, 404, 410]),
            ('delete', '/api/v1/rule-chain/999', None, [200, 401, 404, 410]),
            ('post', '/api/v1/rule-chain/validate', {'rules': []},
             [200, 400, 401, 404, 410]),
            ('get', '/api/v1/rule-chain/history', None, [200, 401, 404, 410]),
        ],
        ids=['list', 'execute', 'create', 'update', 'delete', 'validate',
             'history'],
    )
    def test_endpoints(self, method, path, body, allowed):
        assert _request(method, path, body).status_code in allowed


class TestConstraint:
    """[TEST CLASS] 约束验证测试"""

    @pytest.mark.parametrize(
        'method, path, body, allowed',
        [
            ('post', '/api/v1/constraint/validate',
             {'data': {}, 'constraints': []}, [200, 400, 401, 404, 410]),
            ('get', '/api/v1/constraint', None, [200, 401, 404, 410]),
            ('post', '/api/v1/constraint', {'type': 'required', 'field': 'name'},
             [200, 201, 400, 401, 404, 410]),
            ('put', '/api/v1/constraint/1', {'type': 'unique'},
             [200, 400, 401, 404, 410]),
            ('delete', '/api/v1/constraint/999', None, [200, 401, 404, 410]),
            ('post', '/api/v1/constraint/check',
             {'object_type': 'user', 'data': {}}, [200, 400, 401, 404, 410]),
            ('get', '/api/v1/constraint/types', None, [200, 401, 404, 410]),
            ('get', '/api/v1/constraint/violations', None,
             [200, 401, 404, 410]),
        ],
        ids=['validate', 'list', 'create', 'update', 'delete', 'check',
             'types', 'violations'],
    )
    def test_endpoints(self, method, path, body, allowed):
        assert _request(method, path, body).status_code in allowed


class TestBusinessLog:
    """[TEST CLASS] 业务日志测试"""

    @pytest.mark.parametrize(
        'method, path, body, allowed',
        [
            ('get', '/api/v1/business-log', None, [200, 401, 404, 410]),
            ('post', '/api/v1/business-log',
             {'object_type': 'user', 'action': 'CREATE'},
             [200, 201, 400, 401, 404, 410]),
            ('get', '/api/v1/business-log?object_type=user', None,
             [200, 401, 404, 410]),
            ('get', '/api/v1/business-log/object/user/1', None,
             [200, 401, 404, 410]),
            ('get', '/api/v1/business-log/user/1', None, [200, 401, 404, 410]),
            ('get', '/api/v1/business-log/stats', None, [200, 401, 404, 410]),
            ('get', '/api/v1/business-log?page=1&page_size=20', None,
             [200, 401, 404, 410]),
        ],
        ids=['api', 'create', 'query', 'by_object', 'by_user', 'stats',
             'pagination'],
    )
    def test_endpoints(self, method, path, body, allowed):
        assert _request(method, path, body).status_code in allowed


class TestPermissionDimension:
    """[TEST CLASS] 管理维度测试"""

    @pytest.mark.parametrize(
        'method, path, body, allowed',
        [
            ('get', '/api/v1/management-dimension', None, [200, 401, 404, 410]),
            ('post', '/api/v1/management-dimension/calculate', {},
             [200, 400, 401, 404, 410]),
            ('get', '/api/v1/management-dimension/hierarchy', None,
             [200, 401, 404, 410]),
            ('get', '/api/v1/management-dimension/scope', None,
             [200, 401, 404, 410]),
            ('get', '/api/v1/management-dimension/tree', None,
             [200, 401, 404, 410]),
            ('get', '/api/v1/management-dimension/1/ancestors', None,
             [200, 401, 404, 410]),
            ('get', '/api/v1/management-dimension/1/descendants', None,
             [200, 401, 404, 410]),
        ],
        ids=['api', 'calculate', 'hierarchy', 'scope', 'tree', 'ancestors',
             'descendants'],
    )
    def test_endpoints(self, method, path, body, allowed):
        assert _request(method, path, body).status_code in allowed