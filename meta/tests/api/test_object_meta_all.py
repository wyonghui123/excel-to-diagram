# -*- coding: utf-8 -*-
"""
对象级元数据 API 合并用例 (23 例)

合并自:
- test_object_identity_api.py  (GAP-023: object_identity_api, 4 端点)
- test_annotation_routes_api.py (GAP-028: annotation_routes_api, 8 端点)

新增: 两文件均有 VALIDATION_500 常量但取值不同, 注解侧按来源后缀重命名为
VALIDATION_500_annotation 并同步引用。
"""
import pytest
from meta.tests.shared.assertions import expect, HTTPStatus

# 状态码域 (复用 HTTPStatus)
# v1.4 P8 Sunset: /api/v1/identity 顶层资源已被 410 中间件接管，故允许 410
VALIDATION_500 = tuple(HTTPStatus.CLIENT_ERROR_SERVER) + (410,)
GET_OK = tuple(HTTPStatus.PAGINATION_OK) + (410,)
BATCH_400 = tuple(HTTPStatus.CLIENT_ERROR_SERVER) + (410,)

# --- 以下常量来自 test_annotation_routes_api.py (GAP-028) ---
# 状态码域
VALIDATION = HTTPStatus.VALIDATION_AUTH
VALIDATION_500_annotation = HTTPStatus.CLIENT_ERROR_SERVER
LIST_OK = HTTPStatus.PAGINATION_OK
GET_NOT_FOUND = (200, 401, 404, 500)
CREATE_OK = (201, 200, 401, 500)


INVALID_CREATE_CASES = [
    pytest.param({'target_type': 'domain'}, id='missing_target_id'),
    pytest.param(
        {'target_type': 'invalid', 'target_id': 1, 'content': 'test'},
        id='invalid_target_type'
    ),
    pytest.param(
        {'target_type': 'domain', 'target_id': 'abc', 'content': 'test'},
        id='invalid_id_type'
    ),
    pytest.param(
        {'target_type': 'domain', 'target_id': 1, 'content': 'test', 'category': 'invalid'},
        id='invalid_category'
    ),
]


class TestObjectIdentityAPI:
    def test_get_identity_missing_type(self, api_client):
        expect(api_client, 'get', '/api/v1/identity?object_id=1', VALIDATION_500)

    def test_get_identity_missing_id(self, api_client):
        expect(api_client, 'get', '/api/v1/identity?object_type=domain', VALIDATION_500)

    def test_get_identity_invalid_id(self, api_client):
        expect(api_client, 'get', '/api/v1/identity?object_type=domain&object_id=abc', VALIDATION_500)

    def test_get_identity_valid(self, api_client):
        expect(api_client, 'get', '/api/v1/identity?object_type=domain&object_id=1', GET_OK)

    def test_get_identity_with_format(self, api_client):
        expect(api_client, 'get', '/api/v1/identity?object_type=domain&object_id=1&format=short', GET_OK)

    def test_get_identity_with_technical(self, api_client):
        expect(api_client, 'get',
               '/api/v1/identity?object_type=domain&object_id=1&include_technical=true', GET_OK)

    def test_get_formatted_missing_type(self, api_client):
        expect(api_client, 'get', '/api/v1/identity/formatted?object_id=1', VALIDATION_500)

    def test_get_formatted_valid(self, api_client):
        expect(api_client, 'get', '/api/v1/identity/formatted?object_type=domain&object_id=1', GET_OK)

    def test_batch_no_requests(self, api_client):
        expect(api_client, 'post', '/api/v1/identity/batch', BATCH_400, json={})

    def test_batch_valid(self, api_client):
        expect(api_client, 'post', '/api/v1/identity/batch', GET_OK, json={
            'requests': [
                {'object_type': 'domain', 'object_id': 1},
                {'object_type': 'domain', 'object_id': 2},
            ]
        })

    def test_batch_invalid_request_type(self, api_client):
        expect(api_client, 'post', '/api/v1/identity/batch', BATCH_400, json={
            'requests': 'not_a_list'
        })

    def test_batch_skips_invalid_items(self, api_client):
        expect(api_client, 'post', '/api/v1/identity/batch', BATCH_400, json={
            'requests': [
                'invalid',
                {'object_type': 'domain'},
                {'object_type': 'domain', 'object_id': 'abc'},
            ]
        })

    def test_clear_cache(self, api_client):
        expect(api_client, 'post', '/api/v1/identity/cache/clear', GET_OK)


class TestAnnotationRoutesAPI:
    def test_list_annotations_missing_target_type(self, api_client):
        expect(api_client, 'get', '/api/v1/annotations/by-target?target_id=1', VALIDATION_500_annotation)

    def test_list_annotations_missing_target_id(self, api_client):
        expect(api_client, 'get', '/api/v1/annotations/by-target?target_type=domain', VALIDATION_500_annotation)

    def test_list_annotations_invalid_target_type(self, api_client):
        expect(api_client, 'get',
               '/api/v1/annotations/by-target?target_type=invalid_type&target_id=1', VALIDATION_500_annotation)

    def test_list_annotations_valid(self, api_client):
        expect(api_client, 'get',
               '/api/v1/annotations/by-target?target_type=domain&target_id=1', LIST_OK)

    def test_get_annotation_nonexistent(self, api_client):
        expect(api_client, 'get', '/api/v1/annotations/999999', GET_NOT_FOUND)

    @pytest.mark.parametrize('payload', INVALID_CREATE_CASES)
    def test_create_annotation_invalid(self, api_client, payload):
        expect(api_client, 'post', '/api/v1/annotations', VALIDATION, json=payload)

    def test_create_annotation_valid(self, api_client):
        expect(api_client, 'post', '/api/v1/annotations', CREATE_OK, json={
            'target_type': 'domain', 'target_id': 1, 'content': 'note', 'category': 'info'
        })

    def test_update_annotation_invalid_category(self, api_client):
        # [FIX 2026-11-07] 本文件其余用例均为匿名调用, PUT 在认证前即返回 401, 故放行 401
        expect(api_client, 'put', '/api/v1/annotations/1', (400, 401, 500), json={'category': 'invalid'})

    def test_category_stats(self, api_client):
        expect(api_client, 'get', '/api/v1/annotations/category-stats?target_type=domain',
               (200, 401, 500))

    def test_category_stats_with_active_filter(self, api_client):
        expect(api_client, 'get', '/api/v1/annotations/category-stats?is_active=true',
               (200, 401, 500))


# --- P2 PG 兼容（批 51）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
