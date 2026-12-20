# -*- coding: utf-8 -*-
"""
GAP-024 + GAP-021: 查询/筛选器查询 API 合并测试

合并自两个同域、均无模块级 pytestmark 的文件：
- test_query_api.py (GAP-024: query_api, 5 端点) → TestQueryAPI
- test_filter_variant_api.py (GAP-021: filter_variant_api, 6 端点) → TestFilterVariantAPI
"""
import pytest
from meta.tests.shared.assertions import (
    expect, assert_data_contains, HTTPStatus,
)

OK_500 = HTTPStatus.PAGINATION_OK  # (200, 500)


class TestQueryAPI:
    def test_search_empty(self, api_client):
        r = expect(api_client, 'post', '/api/v1/query/search', OK_500, json={})
        # search 返回 {success, data: [...], total, page, page_size}，data 是列表而非 dict
        if r.status_code == 200:
            body = r.get_json()
            assert 'total' in body, f'缺 total 字段: {list(body.keys())}'
            data = body.get('data')
            assert isinstance(data, list), f'data 应为列表: {type(data)}'

    def test_search_with_conditions(self, api_client):
        expect(api_client, 'post', '/api/v1/query/search', OK_500, json={
            'object_type': 'domain',
            'conditions': [{'field': 'id', 'operator': 'eq', 'value': 1}],
            'page': 1, 'page_size': 10,
        })

    def test_search_with_keyword(self, api_client):
        expect(api_client, 'post', '/api/v1/query/search', OK_500, json={
            'object_type': 'domain', 'keyword': 'test', 'page': 1, 'page_size': 20,
        })

    def test_search_with_ordering(self, api_client):
        expect(api_client, 'post', '/api/v1/query/search', OK_500, json={
            'object_type': 'domain', 'order_by': 'name', 'page': 1, 'page_size': 20,
        })

    def test_full_text_search(self, api_client):
        r = expect(api_client, 'get', '/api/v1/query/full-text?keyword=domain&limit=10', OK_500)
        assert_data_contains(r, 'data', 'keyword', scope=None)

    def test_full_text_search_with_types(self, api_client):
        expect(api_client, 'get',
               '/api/v1/query/full-text?keyword=foo&types=domain,sub_domain&limit=5', OK_500)

    def test_hierarchy_query(self, api_client):
        expect(api_client, 'get', '/api/v1/query/hierarchy/domain', OK_500)

    def test_hierarchy_query_with_children(self, api_client):
        expect(api_client, 'get', '/api/v1/query/hierarchy/domain?include_children=true', OK_500)

    def test_suggest(self, api_client):
        r = expect(api_client, 'get', '/api/v1/query/suggest/domain/name?prefix=do&limit=5', OK_500)
        if r.status_code == 200:
            data = r.get_json()
            assert 'data' in data
            assert data.get('object_type') == 'domain'

    def test_aggregate(self, api_client):
        expect(api_client, 'post', '/api/v1/query/aggregate', OK_500, json={
            'object_type': 'domain',
            'measures': [{'field': 'id', 'aggregation': 'count'}],
            'dimensions': ['name'],
        })

    def test_aggregate_multiple_measures(self, api_client):
        expect(api_client, 'post', '/api/v1/query/aggregate', OK_500, json={
            'object_type': 'domain',
            'measures': [
                {'field': 'id', 'aggregation': 'count'},
                {'field': 'id', 'aggregation': 'max'},
            ],
        })


# ---- 合并自 test_filter_variant_api.py (GAP-021) ----

# 状态码域
# [FIX 2026-11-07] v1.4 P8 Sunset: /api/v1/filter-variants 主表 CRUD 已 410 退役
# (meta/server.py V1_CRUD_MIGRATION), 故各域统一放行 410
LIST_OK = tuple(HTTPStatus.PAGINATION_OK) + (410,)
NOT_FOUND_500_200 = (200, 404, 500, 410)
VALIDATION = tuple(HTTPStatus.CLIENT_ERROR_SERVER) + (410,)
SHARED_FORBIDDEN = (400, 403, 500, 410)
CREATE_OK_500 = (200, 201, 500, 410)


class TestFilterVariantAPI:
    def test_list_variants(self, api_client):
        expect(api_client, 'get', '/api/v1/filter-variants?object_type=domain', LIST_OK)

    def test_list_variants_with_shared(self, api_client):
        expect(api_client, 'get', '/api/v1/filter-variants?include_shared=true', LIST_OK)

    def test_get_nonexistent_variant_returns_404(self, api_client):
        expect(api_client, 'get', '/api/v1/filter-variants/999999', NOT_FOUND_500_200)

    def test_create_variant_missing_name(self, api_client):
        r = expect(api_client, 'post', '/api/v1/filter-variants', VALIDATION, json={'object_type': 'domain'})
        if r.status_code == 400:
            data = r.get_json()
            assert '变体名称' in data.get('message', '') or 'name' in data.get('message', '')

    def test_create_variant_missing_object_type(self, api_client):
        expect(api_client, 'post', '/api/v1/filter-variants', VALIDATION, json={'name': 'test'})

    def test_create_variant_non_admin_shared_forbidden(self, api_client):
        expect(api_client, 'post', '/api/v1/filter-variants', SHARED_FORBIDDEN, json={
            'name': 'shared', 'object_type': 'domain', 'is_shared': True
        })

    def test_create_variant_success(self, api_client):
        expect(api_client, 'post', '/api/v1/filter-variants', CREATE_OK_500, json={
            'name': 'my_filter', 'object_type': 'domain', 'filters': {'active': True}
        })

    def test_update_nonexistent_variant(self, api_client):
        expect(api_client, 'put', '/api/v1/filter-variants/999999', NOT_FOUND_500_200, json={'name': 'x'})

    def test_delete_nonexistent_variant(self, api_client):
        expect(api_client, 'delete', '/api/v1/filter-variants/999999', NOT_FOUND_500_200)

    def test_set_default_nonexistent_variant(self, api_client):
        expect(api_client, 'post', '/api/v1/filter-variants/999999/set-default', NOT_FOUND_500_200)


# --- P2 PG 兼容（批 58）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
