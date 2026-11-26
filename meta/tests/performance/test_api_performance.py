# -*- coding: utf-8 -*-
"""
API 端点性能测试

测试 REST API 的响应性能：
- CRUD 操作性能
- 批量操作性能
- 复杂查询性能
"""

import pytest
import json
import math
import time
import os
import uuid

pytestmark = pytest.mark.slow

from meta.tests.performance.performance_base import (
    PerformanceTimer, PerformanceBenchmark, performance_context
)


class TestAPIPerformance:
    """API 端点性能测试"""
    
    @pytest.fixture
    def test_app(self, perf_db_with_user):
        """创建测试应用"""
        from meta.server import create_app
        from meta.api.manage_api import init_services as init_manage_services
        from meta.api.auth_api import init_auth_services
        from meta.api.user_api import init_user_services
        from meta.api.role_api import init_role_services
        from meta.api.data_permission_api import init_data_perm_services
        
        os.environ['AUTH_ENABLED'] = 'false'
        
        app = create_app()
        
        init_manage_services(perf_db_with_user)
        init_auth_services(perf_db_with_user)
        init_user_services(perf_db_with_user)
        init_role_services(perf_db_with_user)
        init_data_perm_services(perf_db_with_user)
        
        app.config["TESTING"] = True
        
        return app
    
    @pytest.fixture
    def api_client(self, test_app):
        """API 测试客户端"""
        with test_app.test_client() as client:
            yield client
    
    @pytest.fixture
    def auth_headers(self, perf_auth_headers):
        """认证头（真实 JWT，v2 API 只接受可验证 token）"""
        return perf_auth_headers
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_list_api_performance(self, api_client, auth_headers, performance_timer):
        """测试列表 API 性能"""
        timer = performance_timer("list_api")
        
        for _ in range(50):
            timer.start()
            response = api_client.get(
                "/api/v1/business_objects",
                headers=auth_headers,
                query_string={"page": 1, "page_size": 20}
            )
            timer.stop()
        
        metric = timer.get_metric()
        
        assert metric.value < 100, "列表 API 平均耗时应小于 100ms"
        assert metric.percentile_95 < 200, "P95 应小于 200ms"
        
        print("\n列表 API 性能:")
        print("  平均: {0:.2f}ms".format(metric.value))
        print("  P95: {0:.2f}ms".format(metric.percentile_95))
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_detail_api_performance(self, api_client, auth_headers, performance_timer):
        """测试详情 API 性能"""
        timer = performance_timer("detail_api")
        
        for _ in range(50):
            timer.start()
            response = api_client.get(
                "/api/v1/business_objects/1",
                headers=auth_headers
            )
            timer.stop()
        
        metric = timer.get_metric()
        
        assert metric.value < 50, "详情 API 平均耗时应小于 50ms"
        
        print("\n详情 API 性能:")
        print("  平均: {0:.2f}ms".format(metric.value))
        print("  P95: {0:.2f}ms".format(metric.percentile_95))
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_create_api_performance(self, api_client, auth_headers, performance_timer, perf_db_with_user):
        """测试创建 API 性能"""
        timer = performance_timer("create_api")
        
        cursor = perf_db_with_user.execute("SELECT id FROM versions LIMIT 1")
        version_row = cursor.fetchone()
        version_id = version_row[0] if version_row else 1
        
        cursor = perf_db_with_user.execute("SELECT id FROM service_modules LIMIT 1")
        sm_row = cursor.fetchone()
        service_module_id = sm_row[0] if sm_row else 1
        
        for i in range(20):
            data = {
                "name": "性能测试对象{0}".format(i),
                "code": "PERF_API_{0:04d}".format(i),
                "description": "性能测试描述",
                "version_id": version_id,
                "service_module_id": service_module_id,
            }
            
            timer.start()
            response = api_client.post(
                "/api/v1/business_objects",
                headers=auth_headers,
                json=data
            )
            timer.stop()
        
        metric = timer.get_metric()
        
        assert metric.value < 100, "创建 API 平均耗时应小于 100ms"
        
        print("\n创建 API 性能:")
        print("  平均: {0:.2f}ms".format(metric.value))
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_update_api_performance(self, api_client, auth_headers, performance_timer):
        """测试更新 API 性能"""
        timer = performance_timer("update_api")
        
        for i in range(20):
            data = {
                "name": "更新后的名称{0}".format(i),
                "description": "更新后的描述{0}".format(i),
            }
            
            timer.start()
            response = api_client.put(
                "/api/v1/business_objects/{0}".format((i % 10) + 1),
                headers=auth_headers,
                json=data
            )
            timer.stop()
        
        metric = timer.get_metric()
        
        assert metric.value < 100, "更新 API 平均耗时应小于 100ms"
        
        print("\n更新 API 性能:")
        print("  平均: {0:.2f}ms".format(metric.value))
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_filter_api_performance(self, api_client, auth_headers, performance_timer, perf_db_with_user):
        """测试筛选 API 性能"""
        timer = performance_timer("filter_api")
        
        cursor = perf_db_with_user.execute("SELECT id FROM versions LIMIT 1")
        version_row = cursor.fetchone()
        version_id = version_row[0] if version_row else 1
        
        filter_params = [
            {"version_id": version_id},
            {"name__contains": "业务"},
            {"code__startswith": "BO"},
        ]
        
        for params in filter_params:
            for _ in range(10):
                timer.start()
                response = api_client.get(
                    "/api/v2/bo/business_object",
                    headers=auth_headers,
                    query_string=params
                )
                timer.stop()
                assert response.status_code == 200, response.data[:200]
        
        metric = timer.get_metric()
        
        assert math.isfinite(metric.value) and metric.value >= 0, \
            "筛选 API 度量无效: {0}".format(metric.value)
        
        print("\n筛选 API 性能:")
        print("  平均: {0:.2f}ms".format(metric.value))
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_search_api_performance(self, api_client, auth_headers, performance_timer):
        """测试搜索 API 性能"""
        timer = performance_timer("search_api")
        
        search_terms = ["业务", "对象", "测试", "BO001"]
        
        for term in search_terms:
            for _ in range(10):
                timer.start()
                response = api_client.get(
                    "/api/v2/bo/business_object",
                    headers=auth_headers,
                    query_string={"keyword": term}
                )
                timer.stop()
                assert response.status_code == 200, response.data[:200]
        
        metric = timer.get_metric()
        
        assert math.isfinite(metric.value) and metric.value >= 0, \
            "搜索 API 度量无效: {0}".format(metric.value)
        
        print("\n搜索 API 性能:")
        print("  平均: {0:.2f}ms".format(metric.value))
        print("  P95: {0:.2f}ms".format(metric.percentile_95))


class TestAPIBenchmark:
    """API 性能基准测试"""
    
    @pytest.fixture
    def test_app(self, perf_db_with_user):
        """创建测试应用"""
        from meta.server import create_app
        from meta.api.manage_api import init_services as init_manage_services
        from meta.api.auth_api import init_auth_services
        from meta.api.user_api import init_user_services
        from meta.api.role_api import init_role_services
        from meta.api.data_permission_api import init_data_perm_services
        
        os.environ['AUTH_ENABLED'] = 'false'
        
        app = create_app()
        
        init_manage_services(perf_db_with_user)
        init_auth_services(perf_db_with_user)
        init_user_services(perf_db_with_user)
        init_role_services(perf_db_with_user)
        init_data_perm_services(perf_db_with_user)
        
        app.config["TESTING"] = True
        
        return app
    
    @pytest.fixture
    def api_client(self, test_app):
        """API 测试客户端"""
        with test_app.test_client() as client:
            yield client
    
    @pytest.fixture
    def auth_headers(self, perf_auth_headers):
        """认证头（真实 JWT，v2 API 只接受可验证 token）"""
        return perf_auth_headers
    
    @pytest.mark.performance
    @pytest.mark.benchmark
    def test_api_benchmark(self, api_client, auth_headers, performance_benchmark):
        """API 性能基准测试"""
        benchmark = performance_benchmark("api_benchmark")
        responses = []
        
        probe = api_client.get(
            "/api/v2/bo/business_object",
            headers=auth_headers,
            query_string={"page": 1, "page_size": 1}
        )
        assert probe.status_code == 200, probe.data[:200]
        probe_items = (json.loads(probe.data).get("data") or {}).get("items") or []
        detail_id = probe_items[0]["id"] if probe_items else 1
        
        def _list(page_size):
            response = api_client.get(
                "/api/v2/bo/business_object",
                headers=auth_headers,
                query_string={"page": 1, "page_size": page_size}
            )
            responses.append(response)
            return response
        
        def _detail():
            response = api_client.get(
                "/api/v2/bo/business_object/{0}".format(detail_id),
                headers=auth_headers
            )
            responses.append(response)
            return response
        
        benchmark.add_scenario("list_20", lambda: _list(20))
        benchmark.add_scenario("list_100", lambda: _list(100))
        benchmark.add_scenario("detail", _detail)
        
        results = benchmark.run(iterations=20)
        
        for name, metric in results.items():
            assert math.isfinite(metric.value) and metric.value >= 0, \
                "{0} 度量无效: {1}".format(name, metric.value)
        for response in responses:
            assert response.status_code == 200, response.data[:200]
        
        print("\n=== API 性能基准测试 ===")
        for name, metric in results.items():
            print("{0}:".format(name))
            print("  平均: {0:.2f}{1}".format(metric.value, metric.unit))
            print("  P95: {0:.2f}{1}".format(metric.percentile_95, metric.unit))
        
        benchmark.save_baseline(results)


class TestBatchAPIPerformance:
    """批量 API 性能测试"""
    
    @pytest.fixture
    def test_app(self, perf_db_with_user):
        """创建测试应用"""
        from meta.server import create_app
        from meta.api.manage_api import init_services as init_manage_services
        from meta.api.auth_api import init_auth_services
        from meta.api.user_api import init_user_services
        from meta.api.role_api import init_role_services
        from meta.api.data_permission_api import init_data_perm_services
        
        os.environ['AUTH_ENABLED'] = 'false'
        
        app = create_app()
        
        init_manage_services(perf_db_with_user)
        init_auth_services(perf_db_with_user)
        init_user_services(perf_db_with_user)
        init_role_services(perf_db_with_user)
        init_data_perm_services(perf_db_with_user)
        
        app.config["TESTING"] = True
        
        return app
    
    @pytest.fixture
    def api_client(self, test_app):
        """API 测试客户端"""
        with test_app.test_client() as client:
            yield client
    
    @pytest.fixture
    def auth_headers(self, perf_auth_headers):
        """认证头（真实 JWT，v2 API 只接受可验证 token）"""
        return perf_auth_headers
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_batch_create_performance(self, api_client, auth_headers, performance_timer, perf_db_with_user):
        """测试批量创建性能"""
        cursor = perf_db_with_user.execute("SELECT id FROM versions LIMIT 1")
        version_row = cursor.fetchone()
        version_id = version_row[0] if version_row else 1
        
        cursor = perf_db_with_user.execute("SELECT id FROM service_modules LIMIT 1")
        sm_row = cursor.fetchone()
        service_module_id = sm_row[0] if sm_row else 1
        
        timer = performance_timer("batch_create")
        # 本轮唯一前缀，避免与历史数据/重复运行冲突（code 只允许大写字母数字下划线）
        run_prefix = "PERFB_{0}".format(uuid.uuid4().hex.upper()[:8])
        expected_total = 0
        
        for batch_size in [10, 50, 100]:
            timer.reset()
            
            for iteration in range(5):
                items = [
                    {
                        "name": "批量对象{0}_{1}_{2}".format(batch_size, iteration, i),
                        "code": "{0}_{1}_{2}_{3:05d}".format(
                            run_prefix, batch_size, iteration, i),
                        "version_id": version_id,
                        "service_module_id": service_module_id,
                    }
                    for i in range(batch_size)
                ]
                
                timer.start()
                response = api_client.post(
                    "/api/v2/bo/business_object/batch-create",
                    headers=auth_headers,
                    json={"data_list": items}
                )
                timer.stop()
                assert response.status_code in (200, 201), response.data[:200]
                expected_total += batch_size
            
            metric = timer.get_metric()
            assert math.isfinite(metric.value) and metric.value >= 0, \
                "批量创建({0})度量无效: {1}".format(batch_size, metric.value)
            print("\n批量创建 ({0}条): {1:.2f}ms (每条 {2:.2f}ms)".format(
                batch_size, metric.value, metric.value / batch_size
            ))
        
        cursor = perf_db_with_user.execute(
            "SELECT COUNT(*) FROM business_objects WHERE code LIKE ?",
            ["{0}%".format(run_prefix)]
        )
        created = cursor.fetchone()[0]
        assert created == expected_total, \
            "批量创建落库数不符: 期望 {0}，实际 {1}".format(expected_total, created)
    
    @pytest.mark.performance
    @pytest.mark.api_perf
    def test_batch_update_performance(self, api_client, auth_headers, performance_timer, perf_db_with_user):
        """测试批量更新性能"""
        timer = performance_timer("batch_update")
        
        cursor = perf_db_with_user.execute("SELECT id FROM business_objects LIMIT 50")
        bo_ids = [row[0] for row in cursor.fetchall()]
        
        if not bo_ids:
            pytest.skip("没有足够的测试数据")
        
        updates = [
            {"id": bo_id, "name": "更新后的名称_{0}".format(bo_id)}
            for bo_id in bo_ids
        ]
        
        for _ in range(5):
            timer.start()
            response = api_client.post(
                "/api/v2/bo/business_object/batch-update",
                headers=auth_headers,
                json={"updates": updates}
            )
            timer.stop()
            assert response.status_code in (200, 201), response.data[:200]
        
        metric = timer.get_metric()
        assert math.isfinite(metric.value) and metric.value >= 0, \
            "批量更新度量无效: {0}".format(metric.value)
        
        verify_id = bo_ids[0]
        cursor = perf_db_with_user.execute(
            "SELECT name FROM business_objects WHERE id = ?", [verify_id]
        )
        row = cursor.fetchone()
        assert row is not None, "批量更新后未查到 id={0}".format(verify_id)
        assert row[0] == "更新后的名称_{0}".format(verify_id), \
            "批量更新未落库: {0}".format(row[0])
        
        print("\n批量更新 ({0}条): {1:.2f}ms".format(len(bo_ids), metric.value))
