# -*- coding: utf-8 -*-
"""P2-A 释放认领 API 层：401 / 403 / 404 / 409 映射（A-7 / A-8）。

服务函数直接调用（不启 Flask），数据源与登录态用 monkeypatch 注入。
ALLOW_RAW_SQL: 测试替身直接建 tasks / task_events 表并写 raw SQL。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json  # noqa: E402

import pytest  # noqa: E402

pytestmark = pytest.mark.unit

import meta.api.task_inbox_api as api  # noqa: E402
from meta.core.task_assignment import claim_task  # noqa: E402

T0_ISO = "2026-10-02T09:00:00"


def _prepare_schema(source):
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_schema import ensure_task_tables

    ensure_task_tables(source)
    ensure_task_event_tables(source)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(tmp_path_factory, "task_release_tpl",
                                 _prepare_schema)


@pytest.fixture()
def ds(tmp_path, _template):
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(_template, tmp_path / "task_release.db")


def _task(ds, *, status="ready", assignee=None, candidates=("u1", "u2")):
    ds.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, "
        "assign_policy, executor_assignee, executor_candidates, "
        "claim_timeout_seconds, workflow_run_id, created_at, updated_at) "
        "VALUES (?, ?, 'automation', ?, 'human', 'claim', ?, ?, 300, 'R-1', ?, ?)",
        ("T-1", "测试任务", status, assignee, json.dumps(list(candidates)),
         T0_ISO, T0_ISO),
    )


def _wire(monkeypatch, ds, actor):
    monkeypatch.setattr(api, '_platform_ds', lambda: ds)
    monkeypatch.setattr(api, '_actor', lambda user: actor)


def test_release_成功(ds, monkeypatch):
    _task(ds)
    claim_task(ds, "T-1", "u1")
    _wire(monkeypatch, ds, "u1")

    payload, code = api.task_release_service("T-1", user={"user_id": "u1"})

    assert code == 200
    assert payload["data"]["status"] == "ready"
    assert ds.execute("SELECT status, executor_assignee FROM tasks WHERE id='T-1'"
                      ).fetchone() == ("ready", None)


def test_release_无关者404不泄露存在性(ds, monkeypatch):
    _task(ds)
    claim_task(ds, "T-1", "u1")
    _wire(monkeypatch, ds, "u9")            # 既非候选也非当前认领人 → 不可见

    payload, code = api.task_release_service("T-1", user={"user_id": "u9"})

    assert code == 404                      # 行级可见性 fail-closed（先于鉴权）
    assert payload["success"] is False


def test_release_候选但非认领人403(ds, monkeypatch):
    _task(ds)
    claim_task(ds, "T-1", "u1")
    _wire(monkeypatch, ds, "u2")            # 候选 ≠ 认领人：认领可用，释放不可用

    payload, code = api.task_release_service("T-1", user={"user_id": "u2"})

    assert code == 403


def test_release_非claimed状态409(ds, monkeypatch):
    _task(ds)                               # ready，无认领人
    _wire(monkeypatch, ds, "u1")

    payload, code = api.task_release_service("T-1", user={"user_id": "u1"})

    assert code == 409
    assert "不可释放" in payload["message"]


def test_release_未登录401(ds, monkeypatch):
    _task(ds)
    _wire(monkeypatch, ds, None)

    payload, code = api.task_release_service("T-1", user=None)

    assert code == 401


def test_release_不可见任务404(ds, monkeypatch):
    _wire(monkeypatch, ds, "u1")

    payload, code = api.task_release_service("T-404", user={"user_id": "u1"})

    assert code == 404
    assert "不存在" in payload["message"]