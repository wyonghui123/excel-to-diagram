# -*- coding: utf-8 -*-
"""T2-07：任务创建路径写入定义血缘固定键（inputs.template_id/template_version）。"""
import json

import pytest

from meta.core import child_task


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture()
def ds(tmp_path):
    from meta.core.task_async import ensure_async_tables
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_idempotency import ensure_idempotency_table
    from meta.core.task_schema import ensure_task_tables
    from meta.tests.test_db_support import make_ds

    source = make_ds(tmp_path, "lineage.db")
    with source.transaction():
        ensure_task_tables(source)
        ensure_task_event_tables(source)
        ensure_idempotency_table(source)
        ensure_async_tables(source)
    yield source


def _inputs(ds, task_id):
    rows = ds.query("SELECT inputs FROM tasks WHERE id = ?", [task_id])
    raw = rows[0].get("inputs") if hasattr(rows[0], "get") else rows[0][0]
    return json.loads(raw) if isinstance(raw, str) and raw else (raw or {})


def _base_row(task_id, doc_ref_id, **extra):
    row = {
        "id": task_id,
        "doc_ref_type": "work_order",
        "doc_ref_id": doc_ref_id,
        "title": "lineage",
        "type": "execution",
        "status": "pending",
        "executor_type": "system",
    }
    row.update(extra)
    return row


def test_ensure_task_writes_lineage_fixed_keys(ds):
    task_id, created = child_task.ensure_task(
        ds,
        key={"doc_ref_type": "work_order", "doc_ref_id": "wo-1"},
        factory=lambda: _base_row("t-lineage-1", "wo-1"),
        template_id="tpl-1",
        template_version=2,
        workflow_node_id="node-a",
    )
    assert created is True and task_id == "t-lineage-1"
    inputs = _inputs(ds, task_id)
    assert inputs["template_id"] == "tpl-1"
    assert inputs["template_version"] == 2
    assert inputs["workflow_node_id"] == "node-a"


def test_ensure_task_merges_existing_inputs_without_overwrite(ds):
    task_id, _ = child_task.ensure_task(
        ds,
        key={"doc_ref_type": "work_order", "doc_ref_id": "wo-2"},
        factory=lambda: _base_row(
            "t-lineage-2", "wo-2",
            inputs=json.dumps({"custom": "v", "template_id": "keep"})),
        template_id="tpl-2",
        template_version=3,
    )
    inputs = _inputs(ds, task_id)
    assert inputs["custom"] == "v"
    assert inputs["template_id"] == "keep"
    assert inputs["template_version"] == 3
    assert "workflow_node_id" not in inputs


def test_ensure_task_without_lineage_keeps_inputs_empty(ds):
    task_id, _ = child_task.ensure_task(
        ds,
        key={"doc_ref_type": "work_order", "doc_ref_id": "wo-3"},
        factory=lambda: _base_row("t-lineage-3", "wo-3"),
    )
    assert _inputs(ds, task_id) == {}
