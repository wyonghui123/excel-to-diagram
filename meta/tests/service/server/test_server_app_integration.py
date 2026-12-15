# -*- coding: utf-8 -*-
"""[多产品平台] server.py 集成验证（PoC 1 步骤 4）

验证要点:
1. legacy 模式（ENABLED_APPS 未设置）: 不注册任何应用路由, 平台功能零变化
2. 启用应用后: /api/v1/apps/<app_id>/* 可访问
   —— 关键: 不能被 deprecate_v1_crud 中间件按"其他 v1 路径"拦截为 410
3. 启用应用后: 平台路由仍正常

注意: 本文件会真实调用 create_app(), 建议单独运行:
  python d:\\filework\\test.py --file meta/tests/test_server_app_integration.py

对应方案: docs/platform/MULTI_PRODUCT_PLATFORM_ROADMAP.md §6.3 / §6.4.1 / §6.7
"""
import json
import os
import sqlite3
import warnings

import pytest

from meta.core.db_path import get_meta_db_path
from meta.tests.conftest import get_shared_app

APP_ROUTE_PREFIX = "/api/v1/apps/"


def _create_fresh_app():
    """绕过 conftest 的 shared-app 单例, 按当前 env 真实构建一个 app。

    同一进程内重复真实 create_app() 会向全局 bo_framework 追加重复拦截器,
    构建完成后恢复拦截器列表, 避免污染其他用例。
    """
    from meta.core.bo_framework import bo_framework
    before = list(bo_framework._interceptors)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        import meta.server as _server
        _create = getattr(_server, '_original_create_app', _server.create_app)
        try:
            return _create()
        finally:
            bo_framework._interceptors[:] = before


class TestLegacyModeIntegration:
    """ENABLED_APPS 未设置 → 平台行为与改造前一致"""

    @pytest.fixture(scope="class")
    def legacy_app(self):
        """显式按 legacy 模式构建 app, 不受同进程其他用例的 ENABLED_APPS 影响。"""
        os.environ.pop("ENABLED_APPS", None)
        app = _create_fresh_app()
        app.config["TESTING"] = True
        return app

    def test_no_app_routes_registered(self, legacy_app):
        rules = {r.rule for r in legacy_app.url_map.iter_rules()}
        app_rules = [r for r in rules if r.startswith(APP_ROUTE_PREFIX)]
        assert app_rules == [], f"legacy 模式不应注册应用路由, 实际: {app_rules}"

    def test_platform_health_ok(self, legacy_app):
        client = legacy_app.test_client()
        assert client.get("/health").status_code == 200


class TestDomainCommandRoutesNotSunset:
    """域内命令端点（非 BO CRUD）不能被 deprecate_v1_crud 中间件拦截为 410。

    这些端点由独立 Blueprint 提供，路径形如 /api/v1/<segment>/*，
    若未列入 server.py 的 V1_SPECIAL_PREFIXES 会被误判为"已迁移的 v1 CRUD"。
    请求体故意留空：只要不是 410，说明中间件已放行（400/401 属正常参数/认证错误）。
    """

    @pytest.mark.parametrize("path", [
        "/api/v1/config/solve",
        "/api/v1/config/price",
        "/api/v1/config/match",
        "/api/v1/sales-orders/1/lines/1/expand",
    ])
    def test_route_not_blocked(self, path):
        _, client = get_shared_app()
        client.get("/api/v1/auth/dev-login?username=admin")
        resp = client.post(path, json={})
        body = resp.get_data(as_text=True)
        assert resp.status_code != 410, (
            f"{path} 被 deprecate_v1_crud 拦截: {body[:200]}"
        )

    def test_task_board_not_blocked(self):
        """P3-B2 作业层任务看板必须列入 V1_SPECIAL_PREFIXES，否则 GET 被误判为 410。"""
        _, client = get_shared_app()
        client.get("/api/v1/auth/dev-login?username=admin")
        resp = client.get("/api/v1/task-board?scope=pool")
        assert resp.status_code != 410, (
            f"task-board 被 deprecate_v1_crud 拦截: "
            f"{resp.get_data(as_text=True)[:200]}"
        )

    def test_inventory_aging_not_blocked(self):
        """P8 库龄只读端点必须列入 V1_SPECIAL_PREFIXES，否则被误判为 410。"""
        _, client = get_shared_app()
        client.get("/api/v1/auth/dev-login?username=admin")
        resp = client.get("/api/v1/inventory-aging/report?org_id=1")
        assert resp.status_code != 410, (
            f"库龄端点被 deprecate_v1_crud 拦截: "
            f"{resp.get_data(as_text=True)[:200]}"
        )

    def test_retail_endpoints_not_blocked(self):
        """[D14-01] 零售 R1–R6 全部 11 条端点必须放行，不能被 deprecate_v1_crud 判 410。"""
        _, client = get_shared_app()
        client.get("/api/v1/auth/dev-login?username=admin")
        endpoints = [
            ("GET", "/api/v1/retail/stores/1"),
            ("GET", "/api/v1/retail/availability?store_id=1&item_ids=1"),
            ("GET", "/api/v1/retail/prices?store_id=1&item_ids=1"),
            ("POST", "/api/v1/retail/day-close"),
            ("POST", "/api/v1/retail/day-close/1/reconcile"),
            ("POST", "/api/v1/retail/day-close/1/close"),
            ("GET", "/api/v1/retail/day-close/1"),
            ("GET", "/api/v1/retail/day-close/1/payments"),
            ("POST", "/api/v1/retail/transactions"),
            ("POST", "/api/v1/retail/transactions/1/sync"),
            ("GET", "/api/v1/retail/transactions/1"),
        ]
        for method, path in endpoints:
            resp = (client.get(path) if method == "GET"
                    else client.post(path, json={}))
            assert resp.status_code != 410, (
                f"[{method}] {path} 被 deprecate_v1_crud 拦截: "
                f"{resp.get_data(as_text=True)[:200]}"
            )


class TestEnabledAppIntegration:
    """ENABLED_APPS=hello_world → 应用路由可达且平台路由不受影响"""

    @pytest.fixture(scope="class")
    def app_with_apps(self):
        """构建一个启用了 hello_world 的 app（class 级, 只构建一次）。

        不用 monkeypatch（其为 function 级）, 直接操作 os.environ 并复原。
        """
        os.environ["ENABLED_APPS"] = "hello_world"
        try:
            app = _create_fresh_app()
        finally:
            os.environ.pop("ENABLED_APPS", None)
        app.config["TESTING"] = True
        return app

    def test_app_route_reachable(self, app_with_apps):
        """核心断言: 应用路由未被 410 中间件拦截"""
        resp = app_with_apps.test_client().get(
            "/api/v1/apps/hello_world/health"
        )
        assert resp.status_code == 200, (
            f"应用路由被拦截 (status={resp.status_code}): "
            f"{resp.get_data(as_text=True)[:200]}"
        )
        assert resp.get_json()["app"] == "hello_world"

    def test_platform_route_still_ok(self, app_with_apps):
        assert app_with_apps.test_client().get("/health").status_code == 200

    def test_app_route_registered_with_prefix(self, app_with_apps):
        rules = {r.rule for r in app_with_apps.url_map.iter_rules()}
        assert "/api/v1/apps/hello_world/greetings" in rules

    def test_app_bo_table_created(self, app_with_apps):
        """缺口 A: 应用 BO 的表必须被补建"""
        assert _table_exists("greetings"), "应用 BO 表 greetings 未被创建"

    def test_app_menu_created(self, app_with_apps):
        """缺口 B: 应用 BO 的菜单必须被补生成"""
        rows = _query(
            "SELECT menu_code FROM menus WHERE primary_object_type = 'greeting'"
        )
        assert rows, "应用菜单未生成（primary_object_type='greeting' 无记录）"

    def test_app_root_menu_retired_by_layering(self, app_with_apps):
        """应用根菜单仍创建于平台库，但 demo 应用按分层归一化已停用。

        v434/v501 起 `meta.core.menu_layering.apply_layering` 把 DEMO_APP_MENUS
        （app_hello_world / app_warehouse / app_tms）统一置 is_active=0，
        入口由 16 个顶层分组承载 —— 见 service/merged/test_merged_two_apps_menu.py。
        这里只断言「行存在 + 仍是 sidebar 顶层形态」，不再断言可见。
        """
        rows = _query(
            "SELECT is_active, show_in_sidebar FROM menus "
            "WHERE menu_code = 'app_hello_world'"
        )
        assert rows, "应用根菜单 app_hello_world 未创建"
        is_active, show_in_sidebar = rows[0]
        assert is_active == 0, "demo 应用根菜单应已按分层归一化停用"
        assert show_in_sidebar == 1, (
            "根菜单必须 show_in_sidebar=1 才是顶层形态"
            "（否则其子菜单也无处显示）"
        )

    def test_app_menu_attached_to_root(self, app_with_apps):
        """应用内菜单必须挂到根菜单下，否则因 show_in_sidebar=0 不可见"""
        rows = _query(
            "SELECT parent_menu FROM menus WHERE primary_object_type = 'greeting'"
        )
        assert rows, "应用菜单未生成"
        assert rows[0][0] == "app_hello_world", (
            f"应用内菜单未挂到根菜单, parent_menu={rows[0][0]!r}"
        )

    def test_demo_app_menu_hidden_by_menu_api(self, app_with_apps):
        """端到端: demo 应用根菜单不进入菜单 API（分层归一化后的口径）。"""
        client = app_with_apps.test_client()
        client.get("/api/v1/auth/dev-login?username=admin")

        resp = client.get("/api/v1/menu-permission/visible")
        assert resp.status_code == 200, f"菜单 API 异常: {resp.status_code}"

        payload = json.dumps(resp.get_json(), ensure_ascii=False)
        assert "app_hello_world" not in payload, (
            "demo 应用根菜单不应出现在菜单 API（应已由分层归一化停用）—— "
            f"返回内容片段: {payload[:400]}"
        )


def _query(sql, params=()):
    conn = sqlite3.connect(get_meta_db_path())
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _table_exists(table_name: str) -> bool:
    rows = _query(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    )
    return bool(rows)
