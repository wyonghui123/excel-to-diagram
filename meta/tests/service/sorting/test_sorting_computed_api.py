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

pytestmark = pytest.mark.integration


@pytest.fixture(scope='class')
def sorting_query_service():
    ds = get_data_source_for_test()
    query_service = QueryService(ds)
    return ds, query_service


@pytest.fixture(scope='class')
def sorting_query_service_try():
    try:
        ds = get_data_source_for_test()
        query_service = QueryService(ds)
    except Exception:
        ds = None
        query_service = None
    return ds, query_service


class TestComputedFieldApiHelper:
    """共享辅助：构造 admin client + 调 GET /api/v1/bo/<object_type>"""

    @staticmethod
    def _get_admin_client():
        from meta.tests.conftest import get_shared_app
        _, client = get_shared_app()
        # 走 dev-login 拿 httpOnly cookie
        client.get('/api/v1/auth/dev-login?username=admin')
        return client

    @staticmethod
    def _list(client, object_type, **params):
        """调 GET /api/v2/bo/<object_type>，返回 (resp, items)

        注: 前端 boCrudService._request() 默认走 apiV2 = /api/v2，
            对应 bo_bp 的 url_prefix='/api/v2/bo' (见 meta/api/bo_api.py:15)
        """
        # 过滤掉 None 值，避免拼出 ?key=None
        cleaned = {k: v for k, v in params.items() if v is not None}
        qs = '&'.join(f'{k}={v}' for k, v in cleaned.items())
        path = f'/api/v2/bo/{object_type}?{qs}' if qs else f'/api/v2/bo/{object_type}'
        resp = client.get(path)
        if resp.status_code != 200:
            return resp, None
        body = resp.get_json() or {}
        data = body.get('data', {})
        items = data.get('items', []) if isinstance(data, dict) else []
        return resp, items

    @staticmethod
    def _extract_field(items, field):
        """从 items 中提取某字段值列表"""
        return [it.get(field) for it in (items or []) if field in it]


class TestManyToManyCountSortFilter(TestComputedFieldApiHelper):
    """G4 替代: many_to_many 关联 count 字段排序 + 过滤。

    补充 relation_count 在 m2m 路径上的过滤能力（之前只测了排序）。
    """

    def test_business_object_relation_count_sort_desc(self):
        client = self._get_admin_client()
        resp, items = self._list(client, 'business_object', ordering='-relation_count', page_size=10)
        assert resp.status_code == 200, resp.data[:300]
        counts = self._extract_field(items, 'relation_count')
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                a, b = counts[i] or 0, counts[i + 1] or 0
                assert a >= b

    def test_business_object_relation_count_gte_filter(self):
        client = self._get_admin_client()
        resp, items = self._list(client, 'business_object', **{'relation_count__gte': 2}, page_size=20)
        assert resp.status_code == 200, resp.data[:300]
        for it in (items or []):
            assert (it.get('relation_count', 0) or 0) >= 2

    def test_business_object_relation_count_eq_filter(self):
        client = self._get_admin_client()
        resp, items = self._list(client, 'business_object', relation_count=0, page_size=20)
        assert resp.status_code == 200, resp.data[:300]
        for it in (items or []):
            assert (it.get('relation_count', 0) or 0) == 0

    def test_domain_relation_count_gte_filter(self):
        client = self._get_admin_client()
        resp, items = self._list(client, 'domain', **{'relation_count__gte': 1}, page_size=20)
        assert resp.status_code == 200, resp.data[:300]
        for it in (items or []):
            assert (it.get('relation_count', 0) or 0) >= 1


class TestCountRelationsSortRegression(TestComputedFieldApiHelper):
    """relation_count 字段排序回归测试 (FR-2026-06-11)。

    背景：
        - domain / sub_domain / service_module 的 relation_count 列
          computation.type = count_relations，scope = descendants，storage = virtual
        - _build_computed_count_sort_clause 之前只有 count_children 分支，
          count_relations 被 fallback 到默认排序，导致排序静默失效
        - 修复：新增 count_relations 分支，调用 build_count_relations_expr
        - 覆盖：domain / sub_domain / service_module

    验证点：DESC 单调性（a[i] >= a[i+1]）、ASC 单调性、跨页一致性、过滤组合。
    """

    @pytest.mark.parametrize("object_type", ["domain", "sub_domain", "service_module"])
    def test_relation_count_sort_desc_monotonic(self, object_type):
        """DESC 排序单调性：(a[i] >= a[i+1])"""
        client = self._get_admin_client()
        resp, items = self._list(
            client, object_type,
            ordering="-relation_count", page_size=10
        )
        assert resp.status_code == 200, resp.data[:300]
        counts = self._extract_field(items, "relation_count")
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                a = counts[i] if counts[i] is not None else 0
                b = counts[i + 1] if counts[i + 1] is not None else 0
                assert a >= b, (
                    f"{object_type} relation_count DESC monotonicity broken: "
                    f"{counts}"
                )

    @pytest.mark.parametrize("object_type", ["domain", "sub_domain", "service_module"])
    def test_relation_count_sort_asc_monotonic(self, object_type):
        """ASC 排序单调性：(a[i] <= a[i+1])"""
        client = self._get_admin_client()
        resp, items = self._list(
            client, object_type,
            ordering="relation_count", page_size=10
        )
        assert resp.status_code == 200, resp.data[:300]
        counts = self._extract_field(items, "relation_count")
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                a = counts[i] if counts[i] is not None else 0
                b = counts[i + 1] if counts[i + 1] is not None else 0
                assert a <= b, (
                    f"{object_type} relation_count ASC monotonicity broken: "
                    f"{counts}"
                )

    @pytest.mark.parametrize("object_type", ["domain", "sub_domain", "service_module"])
    def test_relation_count_pagination_consistent(self, object_type):
        """跨页单调性：第 1 页末 >= 第 2 页首"""
        client = self._get_admin_client()
        _, p1 = self._list(client, object_type, ordering="-relation_count",
                            page=1, page_size=5)
        _, p2 = self._list(client, object_type, ordering="-relation_count",
                            page=2, page_size=5)
        assert p1 is not None and p2 is not None
        if p1 and p2:
            last_p1 = p1[-1].get('relation_count') if p1[-1].get('relation_count') is not None else 0
            first_p2 = p2[0].get('relation_count') if p2[0].get('relation_count') is not None else 0
            assert last_p1 >= first_p2, (
                f"{object_type} cross-page monotonicity broken: "
                f"page1_last={last_p1} page2_first={first_p2}"
            )

    @pytest.mark.parametrize("object_type", ["domain", "sub_domain", "service_module"])
    def test_relation_count_returns_valid_integers(self, object_type):
        """relation_count 字段应返回整数或 None（不返回错误类型）"""
        client = self._get_admin_client()
        resp, items = self._list(client, object_type, ordering="-relation_count", page_size=5)
        assert resp.status_code == 200, resp.data[:300]
        for it in (items or []):
            v = it.get('relation_count')
            assert v is None or isinstance(v, int), (
                f"{object_type} relation_count returned invalid type: {type(v)}"
            )

    def test_relation_count_sort_combined_with_filter(self):
        """relation_count 排序 + 过滤组合（domain 层）"""
        client = self._get_admin_client()
        resp, items = self._list(
            client, 'domain',
            ordering='-relation_count',
            **{'relation_count__gte': 0},
            page_size=10,
        )
        assert resp.status_code == 200, resp.data[:300]
        counts = [(it.get('relation_count') or 0) for it in (items or [])]
        assert all(c >= 0 for c in counts), f"filter failed: {counts}"
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                assert counts[i] >= counts[i + 1], f"sort failed: {counts}"


class TestCountChildrenSortRegression(TestComputedFieldApiHelper):
    """count_children 字段排序回归测试 (FR-2026-06-10)。

    背景：
        - 领域/子领域/服务模块的 child_count 列
          computation.type = count_children，storage = virtual
        - _execute_computed_field_query 之前只处理 count_relations，
          count_children 被 fallback 到 builder.execute() 导致排序静默失效
        - 修复：新增 count_children DB 排序分支，底层复用
          meta/services/query/computed_subqueries.build_count_children_expr
        - 覆盖：domain(子领域数) / sub_domain(服务模块数) / service_module(业务对象数)

    验证点：DESC 方向单调性（a[i] >= a[i+1]）
    """

    @pytest.mark.parametrize("object_type,field", [
        ("domain",         "child_count"),  # 子领域数量
        ("sub_domain",     "child_count"),  # 服务模块数量
        ("service_module", "child_count"),  # 业务对象数量
    ])
    def test_child_count_sort_desc_monotonic(self, object_type, field):
        """DESC 排序单调性：(a[i] >= a[i+1])"""
        client = self._get_admin_client()
        resp, items = self._list(
            client, object_type,
            ordering=f"-{field}", page_size=10
        )
        assert resp.status_code == 200, resp.data[:300]
        counts = self._extract_field(items, field)
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                a = counts[i] if counts[i] is not None else 0
                b = counts[i + 1] if counts[i + 1] is not None else 0
                assert a >= b, (
                    f"{object_type} {field} DESC monotonicity broken: "
                    f"{counts}"
                )

    @pytest.mark.parametrize("object_type,field", [
        ("domain",         "child_count"),
        ("sub_domain",     "child_count"),
        ("service_module", "child_count"),
    ])
    def test_child_count_sort_asc_monotonic(self, object_type, field):
        """ASC 排序单调性：(a[i] <= a[i+1])"""
        client = self._get_admin_client()
        resp, items = self._list(
            client, object_type,
            ordering=field, page_size=10
        )
        assert resp.status_code == 200, resp.data[:300]
        counts = self._extract_field(items, field)
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                a = counts[i] if counts[i] is not None else 0
                b = counts[i + 1] if counts[i + 1] is not None else 0
                assert a <= b, (
                    f"{object_type} {field} ASC monotonicity broken: "
                    f"{counts}"
                )

    @pytest.mark.parametrize("object_type", ["domain", "sub_domain", "service_module"])
    def test_child_count_pagination_consistent(self, object_type):
        """跨页单调性：第 1 页末 >= 第 2 页首"""
        client = self._get_admin_client()
        _, p1 = self._list(client, object_type, ordering="-child_count",
                           page=1, page_size=5)
        _, p2 = self._list(client, object_type, ordering="-child_count",
                           page=2, page_size=5)
        assert p1 is not None and p2 is not None
        if p1 and p2:
            last_p1 = p1[-1].get('child_count') if p1[-1].get('child_count') is not None else 0
            first_p2 = p2[0].get('child_count') if p2[0].get('child_count') is not None else 0
            assert last_p1 >= first_p2, (
                f"{object_type} cross-page monotonicity broken: "
                f"page1_last={last_p1} page2_first={first_p2}"
            )

    @pytest.mark.parametrize("object_type,field", [
        ("domain",         "child_count"),
        ("sub_domain",     "child_count"),
        ("service_module", "child_count"),
    ])
    def test_child_count_returns_valid_integers(self, object_type, field):
        """child_count 字段应返回整数或 None（不返回错误类型）"""
        client = self._get_admin_client()
        resp, items = self._list(client, object_type, ordering=f"-{field}", page_size=5)
        assert resp.status_code == 200, resp.data[:300]
        for it in (items or []):
            v = it.get(field)
            assert v is None or isinstance(v, int), (
                f"{object_type} {field} returned invalid type: {type(v)}"
            )

    def test_child_count_sort_combined_with_filter(self):
        """child_count 排序 + 过滤组合（domain 层）"""
        client = self._get_admin_client()
        resp, items = self._list(
            client, 'domain',
            ordering='-child_count',
            **{'child_count__gte': 0},
            page_size=10,
        )
        assert resp.status_code == 200, resp.data[:300]
        counts = [(it.get('child_count') or 0) for it in (items or [])]
        assert all(c >= 0 for c in counts), f"filter failed: {counts}"
        if len(counts) >= 2:
            for i in range(len(counts) - 1):
                assert counts[i] >= counts[i + 1], f"sort failed: {counts}"



# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
