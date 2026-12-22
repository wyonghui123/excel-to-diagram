# -*- coding: utf-8 -*-
"""[S9-1] DocFlow 只读 metrics/preview API 契约测试。"""
from __future__ import annotations

import pytest
from flask import Flask

from meta.api.doc_flow_api import doc_flow_bp
from meta.services.doc_flow_service import DocFlowServiceError, init_doc_flow_service

pytestmark = pytest.mark.unit


class _FakeS9Service:
    def __init__(self):
        self.calls = []

    def query_metrics(self, payload):
        self.calls.append(("query_metrics", payload))
        if payload.get("metric") == "boom":
            raise DocFlowServiceError(
                "DOC_FLOW_METRIC_UNKNOWN", "未注册指标: boom", 400)
        if payload.get("metric") == "invalid":
            raise DocFlowServiceError(
                "DOC_FLOW_METRIC_INVALID", "指标配置非法", 400)
        return {
            "metric": payload.get("metric"),
            "status": "resolved",
            "used": 4.0,
            "remaining": 6.0,
            "warnings": [],
        }

    def reversal_preview(self, payload):
        self.calls.append(("reversal_preview", payload))
        if payload.get("original_edge_id") == "missing":
            raise DocFlowServiceError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING", "原边不存在", 404)
        return {
            "simulated": True, "writes": 0, "tier": "C",
            "edge_kind": "red_ink", "allowed": True,
        }

    def returnable_preview(self, payload):
        self.calls.append(("returnable_preview", payload))
        return {
            "simulated": True, "writes": 0, "status": "basis_unresolved",
            "allowed": False, "warnings": ["basis_unresolved"],
        }


@pytest.fixture()
def api_app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(doc_flow_bp)
    fake = _FakeS9Service()
    init_doc_flow_service(fake)
    app.fake_service = fake
    return app


def test_s9_routes_registered(api_app):
    rules = {r.rule for r in api_app.url_map.iter_rules()}
    assert "/api/v2/doc-flow/metrics/query" in rules
    assert "/api/v2/doc-flow/reversal/preview" in rules
    assert "/api/v2/doc-flow/returnable/preview" in rules


def test_metrics_route_requires_login(api_app):
    resp = api_app.test_client().post(
        "/api/v2/doc-flow/metrics/query", json={"metric": "consumed"})
    assert resp.status_code == 401


def test_metrics_query_view_success_and_error_mapping(api_app):
    from meta.api.doc_flow_api import _metrics_query_view
    payload = {
        "tenant_id": 1, "metric": "consumed",
        "subject": {"bo": "delivery_line", "id": "1", "item": "",
                    "pool": "default"},
    }
    with api_app.test_request_context(
            "/api/v2/doc-flow/metrics/query", method="POST", json=payload):
        body, status = _metrics_query_view()
    assert status == 200
    assert body["success"] is True
    assert body["data"]["used"] == pytest.approx(4.0)
    assert body["data"]["remaining"] == pytest.approx(6.0)

    with api_app.test_request_context(
            "/api/v2/doc-flow/metrics/query", method="POST",
            json=dict(payload, metric="boom")):
        error_body, error_status = _metrics_query_view()
    assert error_status == 400
    assert error_body["code"] == "DOC_FLOW_METRIC_UNKNOWN"


def test_metrics_query_view_permission_denied(api_app, monkeypatch):
    import meta.api.doc_flow_api as api_module
    from meta.api.doc_flow_api import _metrics_query_view

    def _deny(bo):
        return api_module._fail("DOC_FLOW_FORBIDDEN", "无权访问对象: %s" % bo, 403)

    monkeypatch.setattr(api_module, "_forbidden", _deny)
    payload = {
        "tenant_id": 1, "metric": "consumed",
        "subject": {"bo": "delivery_line", "id": "1"},
    }
    with api_app.test_request_context(
            "/api/v2/doc-flow/metrics/query", method="POST", json=payload):
        body, status = _metrics_query_view()
    assert status == 403
    assert body["code"] == "DOC_FLOW_FORBIDDEN"
    assert api_app.fake_service.calls == []


def test_reversal_preview_view_zero_write_contract(api_app):
    from meta.api.doc_flow_api import _reversal_preview_view
    payload = {"tier": "C", "original_edge_id": "e1", "quantity": 1.0}
    with api_app.test_request_context(
            "/api/v2/doc-flow/reversal/preview", method="POST", json=payload):
        body, status = _reversal_preview_view()
    assert status == 200
    assert body["data"]["writes"] == 0
    assert body["data"]["edge_kind"] == "red_ink"

    with api_app.test_request_context(
            "/api/v2/doc-flow/reversal/preview", method="POST",
            json=dict(payload, original_edge_id="missing")):
        error_body, error_status = _reversal_preview_view()
    assert error_status == 404
    assert error_body["code"] == "DOC_FLOW_REVERSAL_ANCHOR_MISSING"


def test_returnable_preview_view_reports_basis_unresolved(api_app):
    from meta.api.doc_flow_api import _returnable_preview_view
    payload = {
        "quantity": 2.0, "base_qty": 10.0,
        "subject": {"bo": "delivery_line", "id": "1"},
    }
    with api_app.test_request_context(
            "/api/v2/doc-flow/returnable/preview", method="POST", json=payload):
        body, status = _returnable_preview_view()
    assert status == 200
    assert body["data"]["writes"] == 0
    assert body["data"]["allowed"] is False
    assert "basis_unresolved" in body["data"]["warnings"]


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
