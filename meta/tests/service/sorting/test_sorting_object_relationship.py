# -*- coding: utf-8 -*-
"""
通用排序功能测试

测试场景：
1. 对象列表排序
   - 物理字段排序（name, code, created_at）
   - 虚拟字段排序（relation_count with different scopes）

2. 关系列表排序
   - 物理字段排序（source_code, target_code, relation_code, created_at）
   - 计算字段排序（category_label）

3. 排序方向测试
   - 升序（ASC）
   - 降序（DESC）

4. 分页与排序结合测试
   - 排序后分页是否正确
"""

import sys
import os
import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.tests.test_utils import get_test_db_path, get_data_source_for_test
from meta.services.query_service import QueryService, SearchRequest


def _sorting_data_source():
    """非 SQLite 后端走会话绑定的 PG 数据源，SQLite 保持原路径。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() != _db.BACKEND_SQLITE:
        from meta.tests import pg_test_provider as _pgp
        ds = getattr(_pgp, '_SESSION_DS', None) or getattr(_pgp, '_ACTIVE_PG_DS', None)
        if ds is not None:
            return ds
        from meta.core.datasource import get_platform_data_source
        return get_platform_data_source()
    return get_data_source_for_test()

pytestmark = pytest.mark.integration


@pytest.fixture(scope='class')
def sorting_query_service():
    ds = _sorting_data_source()
    query_service = QueryService(ds)
    return ds, query_service


@pytest.fixture(scope='class')
def sorting_query_service_try():
    try:
        ds = _sorting_data_source()
        query_service = QueryService(ds)
    except Exception:
        ds = None
        query_service = None
    return ds, query_service


class TestObjectListSorting:

    def test_physical_field_sort_asc(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="name",
            sort_order="asc"
        )
        result = qs.search(request)

        data = result.data
        assert isinstance(data, list)

        if len(data) > 1:
            names = [item.get("name", "") for item in data]
            assert names == sorted(names), "Names should be sorted ascending"

    def test_physical_field_sort_desc(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="name",
            sort_order="desc"
        )
        result = qs.search(request)

        data = result.data
        assert isinstance(data, list)

        if len(data) > 1:
            names = [item.get("name", "") for item in data]
            assert names == sorted(names, reverse=True), "Names should be sorted descending"

    def test_created_at_sort(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="created_at",
            sort_order="desc"
        )
        result = qs.search(request)

        assert isinstance(result.data, list)

    def test_sort_with_pagination(self, sorting_query_service):
        ds, qs = sorting_query_service
        request1 = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=10,
            sort_by="name",
            sort_order="asc"
        )
        request2 = SearchRequest(
            object_type="business_object",
            page=2,
            page_size=10,
            sort_by="name",
            sort_order="asc"
        )

        result1 = qs.search(request1)
        result2 = qs.search(request2)

        data1 = result1.data
        data2 = result2.data

        if data1 and data2:
            last_name_page1 = data1[-1].get("name", "")
            first_name_page2 = data2[0].get("name", "")
            assert last_name_page1 <= first_name_page2


class TestVirtualFieldSorting:

    def test_relation_count_sort_business_object(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="relation_count",
            sort_order="desc"
        )
        result = qs.search(request)

        data = result.data
        assert isinstance(data, list)

        if len(data) > 1:
            counts = [item.get("relation_count", 0) for item in data]
            for i in range(len(counts) - 1):
                assert counts[i] >= counts[i + 1]

    def test_relation_count_sort_domain(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="domain",
            page=1,
            page_size=20,
            sort_by="relation_count",
            sort_order="desc"
        )
        result = qs.search(request)

        assert isinstance(result.data, list)

    def test_relation_count_sort_sub_domain(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="sub_domain",
            page=1,
            page_size=20,
            sort_by="relation_count",
            sort_order="desc"
        )
        result = qs.search(request)

        assert isinstance(result.data, list)

    def test_relation_count_sort_service_module(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="service_module",
            page=1,
            page_size=20,
            sort_by="relation_count",
            sort_order="desc"
        )
        result = qs.search(request)

        assert isinstance(result.data, list)

    def test_relation_count_sort_asc(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="relation_count",
            sort_order="asc"
        )
        result = qs.search(request)

        data = result.data
        assert isinstance(data, list)

        if len(data) > 1:
            counts = [item.get("relation_count", 0) for item in data]
            for i in range(len(counts) - 1):
                assert counts[i] <= counts[i + 1]


class TestRelationshipSorting:

    def test_source_code_sort(self, sorting_query_service_try):
        ds, qs = sorting_query_service_try
        if qs is None:
            pytest.fail("Relationship sorting requires complete relationship schema data")
        try:
            request = SearchRequest(
                object_type="relationship",
                page=1,
                page_size=20,
                sort_by="source_code",
                sort_order="asc"
            )
            result = qs.search(request)

            data = result.data
            assert isinstance(data, list)

            if len(data) > 1:
                codes = [item.get("source_code", "") for item in data]
                assert codes == sorted(codes), "source_code should be sorted ascending"
        except Exception as e:
            pytest.fail(f"Relationship sorting requires complete relationship schema data: {e}")

    def test_target_code_sort(self, sorting_query_service_try):
        ds, qs = sorting_query_service_try
        if qs is None:
            pytest.fail("Relationship sorting requires complete relationship schema data")
        try:
            request = SearchRequest(
                object_type="relationship",
                page=1,
                page_size=20,
                sort_by="target_code",
                sort_order="asc"
            )
            result = qs.search(request)

            assert isinstance(result.data, list)
        except Exception as e:
            pytest.fail(f"Relationship sorting requires complete relationship schema data: {e}")

    def test_relation_code_sort(self, sorting_query_service_try):
        ds, qs = sorting_query_service_try
        if qs is None:
            pytest.fail("Relationship sorting requires complete relationship schema data")
        try:
            request = SearchRequest(
                object_type="relationship",
                page=1,
                page_size=20,
                sort_by="relation_code",
                sort_order="asc"
            )
            result = qs.search(request)

            data = result.data
            assert isinstance(data, list)

            if len(data) > 1:
                codes = [item.get("relation_code", "") for item in data]
                assert codes == sorted(codes), "relation_code should be sorted ascending"
        except Exception as e:
            pytest.fail(f"Relationship sorting requires complete relationship schema data: {e}")

    def test_category_label_sort_asc(self, sorting_query_service_try):
        ds, qs = sorting_query_service_try
        if qs is None:
            pytest.fail("Relationship sorting requires complete relationship schema data")
        try:
            request = SearchRequest(
                object_type="relationship",
                page=1,
                page_size=20,
                sort_by="category_label",
                sort_order="asc"
            )
            result = qs.search(request)

            data = result.data
            assert isinstance(data, list)

            if len(data) > 1:
                labels = [item.get("category_label", "") for item in data]
                assert labels == sorted(labels), "category_label should be sorted ascending"
        except Exception as e:
            pytest.fail(f"Relationship sorting requires complete relationship schema data: {e}")

    def test_category_label_sort_desc(self, sorting_query_service_try):
        ds, qs = sorting_query_service_try
        if qs is None:
            pytest.fail("Relationship sorting requires complete relationship schema data")
        try:
            request = SearchRequest(
                object_type="relationship",
                page=1,
                page_size=20,
                sort_by="category_label",
                sort_order="desc"
            )
            result = qs.search(request)

            data = result.data
            assert isinstance(data, list)

            if len(data) > 1:
                labels = [item.get("category_label", "") for item in data]
                assert labels == sorted(labels, reverse=True), "category_label should be sorted descending"
        except Exception as e:
            pytest.fail(f"Relationship sorting requires complete relationship schema data: {e}")

    def test_created_at_sort_relationship(self, sorting_query_service_try):
        ds, qs = sorting_query_service_try
        if qs is None:
            pytest.fail("Relationship sorting requires complete relationship schema data")
        try:
            request = SearchRequest(
                object_type="relationship",
                page=1,
                page_size=20,
                sort_by="created_at",
                sort_order="desc"
            )
            result = qs.search(request)

            assert isinstance(result.data, list)
        except Exception as e:
            pytest.fail(f"Relationship sorting requires complete relationship schema data: {e}")


class TestSortingEdgeCases:

    def test_invalid_sort_field(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="invalid_field_name",
            sort_order="asc"
        )

        # [2026-10-23 防御性语义] 不存在的排序列会被跳过并告警，不再抛 500。
        # 判据见 query_builder.build_sql 的 skipped_sorts 分支。
        result = qs.search(request)
        assert isinstance(result.data, list)

    def test_empty_result_sort(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=20,
            sort_by="name",
            sort_order="asc"
        )
        request.conditions = []
        result = qs.search(request)

        assert isinstance(result.data, list)

    def test_single_item_sort(self, sorting_query_service):
        ds, qs = sorting_query_service
        request = SearchRequest(
            object_type="business_object",
            page=1,
            page_size=1,
            sort_by="name",
            sort_order="asc"
        )
        result = qs.search(request)

        assert isinstance(result.data, list)


class TestComputedSubqueriesMatrix:
    """computed_subqueries 模块单元测试 (FR-2026-06-10)。

    守护 meta/services/query/computed_subqueries 的 is_supported() 和
    build_count_relations_expr / build_count_children_expr 的覆盖矩阵。
    """

    def _import(self):
        from meta.services.query.computed_subqueries import (
            build_count_relations_expr,
            build_count_children_expr,
            is_supported,
        )
        return build_count_relations_expr, build_count_children_expr, is_supported

    # ── count_relations / is_supported ────────────────────────────

    @pytest.mark.parametrize("object_type,scope", [
        ("business_object", "self"),
        ("org",             "self"),
        ("domain",          "descendants"),
        ("sub_domain",      "descendants"),
        ("service_module",  "descendants"),
    ])
    def test_count_relations_is_supported(self, object_type, scope):
        """count_relations: 已知支持的 (object_type, scope) 应返回 True"""
        _, _, is_supported = self._import()
        assert is_supported("count_relations", object_type, scope) is True

    @pytest.mark.parametrize("object_type,scope", [
        ("domain",    "self"),    # domain 没有 source/target_bo_id
        ("org",       "descendants"),  # org 无 descendants 路径
        ("unknown",   "self"),
        ("unknown",   "descendants"),
    ])
    def test_count_relations_not_supported(self, object_type, scope):
        """count_relations: 不支持的组合应返回 False"""
        _, _, is_supported = self._import()
        assert is_supported("count_relations", object_type, scope) is False

    # ── count_children / is_supported ─────────────────────────────

    @pytest.mark.parametrize("object_type", [
        "service_module",
        "sub_domain",
        "domain",
    ])
    def test_count_children_is_supported(self, object_type):
        """count_children: 已注册的对象类型应返回 True"""
        _, _, is_supported = self._import()
        assert is_supported("count_children", object_type) is True

    @pytest.mark.parametrize("object_type", [
        "business_object",   # 无 children
        "org",               # 无 children
        "unknown",
    ])
    def test_count_children_not_supported(self, object_type):
        """count_children: 不支持的对象类型应返回 False"""
        _, _, is_supported = self._import()
        assert is_supported("count_children", object_type) is False

    # ── build_count_relations_expr ─────────────────────────────────

    @pytest.mark.parametrize("object_type,scope", [
        ("business_object", "self"),
        ("org",             "self"),
    ])
    def test_count_relations_self_returns_sql(self, object_type, scope):
        """count_relations scope=self 应返回包含 COUNT(*) 的 SQL"""
        build, _, _ = self._import()
        expr = build("my_table", object_type, scope=scope)
        assert expr is not None
        assert "COUNT(*)" in expr
        assert "my_table.id" in expr

    def test_count_relations_descendants_domain_returns_sql(self):
        """count_relations scope=descendants + domain 应返回递归子查询 SQL"""
        build, _, _ = self._import()
        expr = build("my_domain", "domain", scope="descendants")
        assert expr is not None
        assert "COUNT(DISTINCT r.id)" in expr
        assert "business_objects" in expr
        assert "service_modules" in expr
        assert "sub_domains" in expr

    def test_count_relations_unknown_returns_none(self):
        """未知 object_type 应返回 None（不抛异常）"""
        build, _, _ = self._import()
        expr = build("t", "unknown_obj", scope="self")
        assert expr is None

    # ── build_count_children_expr ───────────────────────────────────

    @pytest.mark.parametrize("object_type,expected_table", [
        ("service_module", "business_objects"),
        ("sub_domain",     "service_modules"),
        ("domain",         "sub_domains"),
    ])
    def test_count_children_returns_sql(self, object_type, expected_table):
        """count_children 应返回包含 COUNT(*) + 正确表名的 SQL"""
        _, build, _ = self._import()
        expr = build("my_table", object_type)
        assert expr is not None
        assert "COUNT(*)" in expr
        assert expected_table in expr
        assert "my_table.id" in expr

    def test_count_children_unknown_returns_none(self):
        """未知 object_type 应返回 None（不抛异常）"""
        _, build, _ = self._import()
        expr = build("t", "unknown")
        assert expr is None

    # ── build_count_subquery_expr 统一入口 ─────────────────────────

    @pytest.mark.parametrize("comp_type,object_type", [
        ("count_relations", "business_object"),
        ("count_children",  "service_module"),
    ])
    def test_build_count_subquery_unified_dispatch(self, comp_type, object_type):
        """统一入口应根据 comp_type 分发到对应 builder"""
        from meta.services.query.computed_subqueries import build_count_subquery_expr
        expr = build_count_subquery_expr(comp_type, "tbl", object_type)
        assert expr is not None
        assert "COUNT" in expr

    def test_build_count_subquery_unknown_type_returns_none(self):
        """未知 comp_type 应返回 None（不抛异常）"""
        from meta.services.query.computed_subqueries import build_count_subquery_expr
        expr = build_count_subquery_expr("count_planets", "tbl", "domain")
        assert expr is None

    # ── unknown comp_type ──────────────────────────────────────────

    def test_is_supported_unknown_type_returns_false(self):
        """未知 comp_type 应返回 False"""
        _, _, is_supported = self._import()
        assert is_supported("count_planets", "domain") is False


# 注：原 TestAuditDerivedFieldSortingExtended（9 项）已删除，原因同上：
# 打的是已 410 的 /api/v1/users。
# 其守护的「无 UPDATE 记录时 updated_at 排序回退 created_at」这一行为，
# 已由上方 TestAuditDerivedFieldSorting（直连 QueryService，走真实 SQL 路径）覆盖。


# --- P2 PG 兼容（批 57）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
