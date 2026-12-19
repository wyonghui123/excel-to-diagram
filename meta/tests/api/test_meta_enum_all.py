# -*- coding: utf-8 -*-
"""统一元数据枚举端点测试（合并自 test_meta_enum_api.py + test_meta_enum_batch.py）

覆盖：
- /api/v2/meta/enums/<name>（permission_level / task_status / hierarchy_level / 未知）
- /api/v2/meta/permission-matrix-schema
- /api/v2/meta/permission-meta
- GET /api/v2/meta/enums/batch
  - 缺 names 参数 → 空对象 {}
  - 未知 name 不返回 500（跳过）
  - color 只允许 success|warning|danger|info|primary，非法值被丢弃
"""

import os
import sys

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def api_client():
    from meta.tests.conftest import get_shared_app

    return get_shared_app()[1]


@pytest.fixture(scope="module")
def admin_headers(api_client):
    from meta.services.auth_provider import UserInfo
    from meta.services.token_service import TokenService

    admin_user = UserInfo(
        user_id="1",
        username="admin",
        display_name="Admin",
        email="admin@test.com",
        roles=["admin"],
        permissions=["*"],
    )
    token, _ = TokenService.create_token(admin_user)
    return {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}


class TestMetaEnums:
    def test_permission_level_enum(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/enums/permission_level", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        values = [item["value"] for item in body["data"]["items"]]
        assert values == ["none", "read", "write", "admin"]

    def test_task_status_enum_from_yaml(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/enums/task_status", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        items = body["data"]["items"]
        assert items, "task_status 枚举不能为空"
        assert all("value" in item and "label" in item for item in items)

    def test_hierarchy_level_enum(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/enums/hierarchy_level", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        items = body["data"]["items"]
        assert items, "hierarchy_level 枚举不能为空"
        assert {"value", "label", "level"} <= set(items[0].keys())

    def test_unknown_enum_is_fail_closed(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/enums/not_exists_enum", headers=admin_headers)
        assert resp.status_code == 404
        body = resp.get_json()
        assert body.get("success") is False

    def test_permission_matrix_schema(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/permission-matrix-schema", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert set(data["group_actions_map"].keys()) == {"view", "edit", "manage"}
        assert data["resource_labels"]
        assert data["action_columns"]

    def test_permission_meta_alias(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/permission-meta", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        data = body.get("data") or {}
        data = data.get("data", data)
        assert data.get("resource_type_labels")
        assert data.get("action_labels")
        assert data.get("resource_action_matrix")


class TestStaticEnumSingleSource:
    """[2026-11-17] 静态枚举 value 集合必须与服务层常量一致（防双真源漂移）。"""

    @staticmethod
    def _values(name: str) -> set:
        from meta.api import meta_enum_api

        return {item["value"] for item in meta_enum_api.STATIC_ENUMS[name]}

    def test_job_and_run_enums_match_store_constants(self):
        from meta.core import job_run_store

        assert self._values("job_run_status") == set(job_run_store.RUN_STATUSES)
        assert self._values("trigger_type") == set(job_run_store.TRIGGER_TYPES)
        assert self._values("run_source") == set(job_run_store.RUN_SOURCES)

    def test_print_enums_match_repository_constants(self):
        from meta.services import print_repository

        assert self._values("print_run_status") == set(print_repository.RUN_STATUSES)
        assert self._values("print_trigger") == set(print_repository.RUN_TRIGGERS)
        assert self._values("print_watermark") == set(print_repository.WATERMARKS)
        assert self._values("print_template_status") == set(print_repository.TEMPLATE_STATUSES)

    def test_job_status_matches_admin_validation(self):
        from meta.api.job_admin_api import _JOB_STATUSES

        assert self._values("job_status") == set(_JOB_STATUSES)

    def test_static_enum_items_have_value_and_label(self):
        from meta.api import meta_enum_api

        for name, items in meta_enum_api.STATIC_ENUMS.items():
            assert items, f"{name} 不能为空"
            for item in items:
                assert item.get("value"), name
                assert item.get("label"), name
            values = [item["value"] for item in items]
            assert len(values) == len(set(values)), f"{name} 存在重复 value"


class TestMetaEnumBatch:
    def test_missing_names_returns_empty_object(self, api_client, admin_headers):
        resp = api_client.get("/api/v2/meta/enums/batch", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        assert body["data"] == {}

    def test_unknown_name_does_not_500(self, api_client, admin_headers):
        resp = api_client.get(
            "/api/v2/meta/enums/batch?names=permission_level,no_such_enum",
            headers=admin_headers,
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body.get("success") is True
        assert "permission_level" in body["data"]
        assert "no_such_enum" not in body["data"]

    def test_invalid_color_filtered(self, api_client, admin_headers, monkeypatch):
        from meta.api import meta_enum_api

        monkeypatch.setattr(
            meta_enum_api,
            "resolve_enum",
            lambda name: [
                {"value": "a", "label": "A", "color": "success", "category": "c1"},
                {"value": "b", "label": "B", "color": "rainbow", "category": "c2"},
                {"value": "c", "label": "C"},
            ],
        )
        resp = api_client.get(
            "/api/v2/meta/enums/batch?names=fake_enum", headers=admin_headers
        )
        assert resp.status_code == 200
        items = resp.get_json()["data"]["fake_enum"]
        by_value = {item["value"]: item for item in items}
        assert by_value["a"]["color"] == "success"
        assert "color" not in by_value["b"]
        assert "color" not in by_value["c"]
        assert by_value["b"]["category"] == "c2"
        allowed = {"success", "warning", "danger", "info", "primary"}
        assert all(item.get("color") in allowed for item in items if "color" in item)

    def test_static_and_yaml_enums_in_one_batch(self, api_client, admin_headers):
        """[UI-Downshift 批次二] 静态枚举 + yaml 枚举可同批下发"""
        names = (
            "job_status,job_run_status,trigger_type,run_source,"
            "print_run_status,print_watermark,diff_line_type,engineering_change_type"
        )
        resp = api_client.get(
            f"/api/v2/meta/enums/batch?names={names}", headers=admin_headers
        )
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        for name in names.split(","):
            assert data.get(name), f"{name} 未下发"
        labels = {item["value"]: item["label"] for item in data["job_run_status"]}
        assert labels["running"] == "运行中"
        colors = {item["value"]: item.get("color") for item in data["diff_line_type"]}
        assert colors["add"] == "success"

    def test_permission_matrix_schema_has_ui_labels(self, api_client, admin_headers):
        """[UI-Downshift 批次二] 权限矩阵 schema 增加 ui_labels 段"""
        resp = api_client.get(
            "/api/v2/meta/permission-matrix-schema", headers=admin_headers
        )
        assert resp.status_code == 200
        ui_labels = resp.get_json()["data"].get("ui_labels") or {}
        assert ui_labels["source"]["auto"] == "跟随菜单"
        assert ui_labels["section_titles"]["dataScope"] == "数据约束"
        assert ui_labels["badge"]["denied"] == "禁止"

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
