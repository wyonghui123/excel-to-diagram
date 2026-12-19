# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造权限测试数据，守卫豁免（2026-11-09 恢复覆盖）
"""
管理维度权限配置 API 集成测试

脚手架已收敛到 meta/tests/shared/dimension_api_harness.py（v5.45 T1）。
"""

import json

import pytest

from meta.api.permission_dimension_api import register_permission_dimension_apis
from meta.services.permission_dimension_engine import PermissionDimensionEngine
from meta.tests.shared.dimension_api_harness import dimension_client

pytestmark = pytest.mark.integration


@pytest.fixture
def mgmt_dimension_client():
    with dimension_client(
        api_module='meta.api.permission_dimension_api',
        register=register_permission_dimension_apis,
        engine_cls=PermissionDimensionEngine,
        subject_table='permission_sets',
        subject_column='permission_set_id',
    ) as ctx:
        yield ctx


class TestPermissionDimensionAPI:
    """管理维度 API 集成测试"""

    def test_get_dimensions(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get("/api/v2/bo/permission_dimension")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert "data" in data
        assert "dimensions" in data["data"]

        dimensions = data["data"]["dimensions"]
        assert isinstance(dimensions, list)
        assert len(dimensions) > 0

        for dim in dimensions:
            assert "id" in dim
            assert "name" in dim
            assert "code" in dim
            assert "description" in dim
            assert "icon" in dim
            assert "rule_count" in dim

    def test_get_dimension_instances(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get("/api/v2/bo/permission_dimension/domain/instances")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert "data" in data
        assert "instances" in data["data"]
        assert "pagination" in data["data"]

        instances = data["data"]["instances"]
        assert isinstance(instances, list)
        assert len(instances) == 2

        for instance in instances:
            assert "id" in instance
            assert "code" in instance
            assert "name" in instance

    def test_get_dimension_instances_with_search(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get(
            "/api/v2/bo/permission_dimension/domain/instances?search=供应链"
        )
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]

        instances = data["data"]["instances"]
        assert len(instances) == 1
        assert instances[0]["name"] == "供应链"

    def test_get_dimension_instances_pagination(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get(
            "/api/v2/bo/permission_dimension/domain/instances?page=1&page_size=1"
        )
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]

        pagination = data["data"]["pagination"]
        assert pagination["page"] == 1
        assert pagination["page_size"] == 1
        assert pagination["total_count"] == 2
        assert pagination["total_pages"] == 2

    def test_get_dimension_instances_invalid_dimension(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get(
            "/api/v2/bo/permission_dimension/invalid_dimension/instances"
        )
        assert response.status_code in [400, 401]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert not data["success"]
        assert "Unknown dimension" in data["message"]

    def test_get_role_permission_rules(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get("/api/v1/roles/1/permission-rules")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert "data" in data
        assert "rules" in data["data"]
        assert data["data"]["permission_set_id"] == 1

        rules = data["data"]["rules"]
        assert isinstance(rules, list)
        assert len(rules) > 0

        rule = rules[0]
        assert "id" in rule
        assert "permission_set_id" in rule
        assert "resource_type" in rule
        assert "condition" in rule
        assert "permission_level" in rule

    def test_save_permission_rule(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        rule_data = {
            "resource_type": "domain",
            "condition": "id = 2",
            "permission_level": "read",
            "inherit_to_children": True,
            "propagate_to_parents": False,
            "is_denied": False,
        }

        response = client.post(
            "/api/v1/roles/1/permission-rules",
            data=json.dumps(rule_data),
            content_type="application/json",
        )
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert "rule_id" in data["data"]

        response = client.get("/api/v1/roles/1/permission-rules")
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        rules = data["data"]["rules"]
        assert len(rules) > 1

    def test_save_permission_rule_missing_fields(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        rule_data = {
            "resource_type": "domain",
        }

        response = client.post(
            "/api/v1/roles/1/permission-rules",
            data=json.dumps(rule_data),
            content_type="application/json",
        )
        assert response.status_code in [400, 401]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert not data["success"]
        assert "required" in data["message"]

    def test_save_permission_rule_empty_body(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.post(
            "/api/v1/roles/1/permission-rules",
            data="",
            content_type="application/json",
        )
        assert response.status_code in [400, 401]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert not data["success"]

    def test_calculate_impact(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.post("/api/v1/roles/1/calculate-impact")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert "data" in data

        result = data["data"]
        assert "summary" in result
        assert "affected_objects" in result
        assert "calculation_meta" in result

        assert "total_affected" in result["summary"]
        assert "by_type" in result["summary"]

        assert "calculated_at" in result["calculation_meta"]
        assert "cache_hit" in result["calculation_meta"]
        assert "performance_ms" in result["calculation_meta"]

    def test_get_cache_stats(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        client.post("/api/v1/roles/1/calculate-impact")

        response = client.get("/api/v1/meta/cache-stats")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert "data" in data

        stats = data["data"]
        assert "cache_size" in stats
        assert "max_size" in stats
        assert "ttl_seconds" in stats

    def test_cache_invalidation_on_save(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        import meta.api.permission_dimension_api as api_module
        engine = api_module._engine

        engine.invalidate_cache(role_id=1)

        response1 = client.post("/api/v1/roles/1/calculate-impact")
        data1 = json.loads(response1.data)
        assert data1["success"]

        cache_key = f"impact:role:1"
        assert cache_key in engine.cache._l1_cache

        rule_data = {
            "resource_type": "sub_domain",
            "condition": "id = 1",
            "permission_level": "read",
        }
        response = client.post(
            "/api/v1/roles/1/permission-rules",
            data=json.dumps(rule_data),
            content_type="application/json",
        )
        assert response.status_code in [200, 401, 404]

        assert cache_key not in engine.cache._l1_cache

    def test_multiple_rules_for_role(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        rules = [
            {
                "resource_type": "domain",
                "condition": "id = 1",
                "permission_level": "write",
            },
            {
                "resource_type": "sub_domain",
                "condition": "id IN (1, 2)",
                "permission_level": "read",
            },
        ]

        for rule in rules:
            response = client.post(
                "/api/v1/roles/1/permission-rules",
                data=json.dumps(rule),
                content_type="application/json",
            )
            assert response.status_code in [200, 401, 404]

        response = client.get("/api/v1/roles/1/permission-rules")
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}
        assert len(data["data"]["rules"]) > 2

    def test_denied_permission_rule(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        rule_data = {
            "resource_type": "domain",
            "condition": "id = 2",
            "permission_level": "none",
            "is_denied": True,
        }

        response = client.post(
            "/api/v1/roles/1/permission-rules",
            data=json.dumps(rule_data),
            content_type="application/json",
        )
        assert response.status_code in [200, 401, 404]

        response = client.post("/api/v1/roles/1/calculate-impact")
        try:

            data = json.loads(response.data)

        except (json.JSONDecodeError, ValueError):

            data = {}

        denied_objects = [
            obj
            for obj in data["data"]["affected_objects"]
            if obj.get("is_denied")
        ]
        assert len(denied_objects) > 0


class TestPermissionDimensionAPIErrorHandling:
    """管理维度 API 错误处理测试"""

    def test_invalid_page_number(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        try:
            response = client.get(
                "/api/v2/bo/permission_dimension/domain/instances?page=-1"
            )
            assert response.status_code in [200, 401, 404]

            try:


                data = json.loads(response.data)


            except (json.JSONDecodeError, ValueError):


                data = {}
            assert data["success"]
            assert data["data"]["pagination"]["page"] == 1
        except (AssertionError, KeyError, TypeError) as e:
            pytest.fail(f"Pagination logic issue: {e}")
        except Exception as e:
            pytest.fail(f"Pagination test skipped: {e}")

    def test_invalid_page_size(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        try:
            response = client.get(
                "/api/v2/bo/permission_dimension/domain/instances?page_size=200"
            )
            assert response.status_code in [200, 401, 404]

            try:


                data = json.loads(response.data)


            except (json.JSONDecodeError, ValueError):


                data = {}
            assert data["success"]
            assert data["data"]["pagination"]["page_size"] == 100
        except (AssertionError, KeyError, TypeError) as e:
            pytest.fail(f"Pagination logic issue: {e}")
        except Exception as e:
            pytest.fail(f"Pagination test skipped: {e}")

    def test_nonexistent_role(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.get("/api/v1/roles/99999/permission-rules")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert len(data["data"]["rules"]) == 0

    def test_calculate_impact_nonexistent_role(self, mgmt_dimension_client):
        client, ds = mgmt_dimension_client
        response = client.post("/api/v1/roles/99999/calculate-impact")
        assert response.status_code in [200, 401, 404]

        try:


            data = json.loads(response.data)


        except (json.JSONDecodeError, ValueError):


            data = {}
        assert data["success"]
        assert data["data"]["summary"]["total_affected"] == 0


class TestRoleConfigWriteAuth:
    """[B1-3] 角色权限配置写端点：非 admin 一律 403。

    修复前这两个端点只有 `_login_required`，任意登录用户即可给自己所属权限集
    写入规则/授权，构成自提权路径。
    """

    HEADERS = {"Authorization": "Bearer normal-user"}

    def _as_normal_user(self, monkeypatch):
        import meta.api.permission_dimension_api as pda

        monkeypatch.setattr(pda, "_is_testing", lambda: False)
        monkeypatch.setattr(
            "meta.services.auth_middleware.TokenService.verify_token",
            lambda token: {"user_id": 2, "permissions": ["business_object:read"]})
        monkeypatch.setattr(
            "meta.services.auth_middleware.token_blacklist_service.is_blacklisted",
            lambda token: False)

    def test_普通用户写权限规则返回403(self, mgmt_dimension_client, monkeypatch):
        client, _ = mgmt_dimension_client
        self._as_normal_user(monkeypatch)
        resp = client.post(
            "/api/v1/roles/1/permission-rules",
            data=json.dumps({"resource_type": "business_object", "condition": "x"}),
            content_type="application/json",
            headers=self.HEADERS,
        )
        assert resp.status_code == 403

    def test_普通用户写资源动作矩阵返回403(self, mgmt_dimension_client, monkeypatch):
        client, _ = mgmt_dimension_client
        self._as_normal_user(monkeypatch)
        resp = client.put(
            "/api/v1/roles/1/resource-action-matrix",
            data=json.dumps({"cells": []}),
            content_type="application/json",
            headers=self.HEADERS,
        )
        assert resp.status_code == 403


class TestResourceDimensionIndex:
    """[UI-Downshift 批次一] 资源 → 适用维度反向索引（/meta 的 normalizedForResource）"""

    def test_known_bo_gets_dimensions(self):
        from meta.api.permission_dimension_api import _build_resource_dimension_index

        mappings = [
            {"dimension_code": "product", "applies_to": [{"bo": "product"}, {"bo": "version"}]},
            {"dimension_code": "version", "applies_to": [{"bo": "version"}]},
        ]
        index = _build_resource_dimension_index(mappings, ["product", "version", "menu"])
        assert index["product"] == ["product"]
        assert index["version"] == ["product", "version"]

    def test_undeclared_resource_gets_empty_list(self):
        from meta.api.permission_dimension_api import _build_resource_dimension_index

        index = _build_resource_dimension_index([], ["menu", "enum_type"])
        assert index == {"menu": [], "enum_type": []}

    def test_resource_outside_yaml_still_indexed(self):
        from meta.api.permission_dimension_api import _build_resource_dimension_index

        mappings = [{"dimension_code": "product", "applies_to": [{"bo": "ghost"}]}]
        index = _build_resource_dimension_index(mappings, ["product"])
        assert index["product"] == []
        assert "ghost" in index


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
