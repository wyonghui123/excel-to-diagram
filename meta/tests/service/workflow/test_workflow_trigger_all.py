# -*- coding: utf-8 -*-
"""后端测试套件 - 编排运行期触发 / 输入注入（C3 事件触发 + S2 outputs→inputs）

本文件由两个来源文件按序合并（分节注释标明来源）:
  - test_workflow_trigger.py（事件触发管道 C3）
  - test_workflow_inputs_injection.py（outputs→inputs 注入 S2）

合并规则: 测试体与断言原样保留；仅合并 import、去重模块级常量 / 夹具 / 助手，
并为消除重名做机械重命名（inputs 的 ds 夹具改为 ii_ds）。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json
from datetime import datetime

import pytest

from meta.core.datasource import get_data_source
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_schema import ensure_task_tables
from meta.core.workflow_definition import WorkflowDefinitionError
from meta.core.workflow_engine import advance_run, list_run_tasks, start_run
from meta.core.workflow_store import publish_workflow
from meta.core.workflow_trigger import (
    TRIGGER_EVENT,
    TriggerSpec,
    WorkflowTriggerError,
    build_event_handler,
    condition_matches,
    handle_task_trigger_event,
    matches_event,
    parse_trigger_expr,
    start_runs_for_event,
)
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

EVENT = "outbound_completed"


# ═════════════════════════════════════════════════════════════════════════════
# 来源: test_workflow_trigger.py
# 后端测试套件 - [C3] 编排触发管道（对象事件 → 唤起 Run）
#
# 覆盖目标（对齐 §12.1 C3 / 综合缝合 §5.3 / roadmap §6.14.4）:
#   1. 定义期闸门: 非法 trigger_expr（缺 event / 非 JSON / 非对象 / when 非白名单）
#      → WorkflowDefinitionError，不落版本行
#   2. 匹配: 事件名相等 + when 条件命中（复用 evaluate_condition 的 ast 白名单）
#   3. 唤起: 命中 → start_run（doc_ref 由 trigger_expr 指定字段从 payload 取；
#      Run inputs = 事件载荷）
#   4. 只扫最新版: 定义升级后在途 Run 不受影响，触发走新版本
#   5. 同一契约: build_event_handler 生成的 handler 与 app.yaml 订阅契约同形
#   6. **复用幂等**: 经 event_consumer.consume_event 消费 → 同一 idempotency_key
#      重复投递不再唤起第二个 Run（不另建幂等机制）
#   7. 手工 event 事件: manual / api / schedule 不参与事件扫描
#
# 注: 平台内部表（tasks / task_events / workflow_*）暂无 Factory；按仓库既有惯例
# 走 raw SQL escape hatch（同 test_decision_effect.py 注释），避免整文件被 conftest
# raw-SQL 门控拦跳。本节 raw 写仅用于**预置任务状态**。
# ═════════════════════════════════════════════════════════════════════════════


# ─────────────────────────────────────────────────────────────────────────────
# 夹具 / 助手
# ─────────────────────────────────────────────────────────────────────────────

def _prepare_wf_trigger_schema(source):
    """任务四表 + 事件账两表 + 幂等去重表（模板只建一次）。"""
    from meta.core.event_consumer import ensure_consumed_table

    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_consumed_table(source)


@pytest.fixture(scope="function")
def _wf_trigger_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "wf_trigger_tpl", _prepare_wf_trigger_schema)


@pytest.fixture()
def ds(tmp_path, _wf_trigger_db_template):
    """独立临时平台库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(_wf_trigger_db_template, tmp_path / "c3.db")


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _node(node_id, step=None, *, parent=None, group=None,
          title="节点", executor="human", **extra):
    node = {"node_id": node_id, "title": title, "executor_type": executor}
    if step is not None:
        node["step_number"] = step
    if parent is not None:
        node["parent_step_number"] = parent
    if group is not None:
        node["group_name"] = group
    node.update(extra)
    return node


def _nodes():
    return [_node("n1", 1, title="受理"), _node("n2", 2, title="复核")]


def _expr(**kw):
    return json.dumps(kw, ensure_ascii=False)


def _publish_event_workflow(ds, *, key="wf-out", event=EVENT, when=None,
                            doc_ref=None, nodes=None, version_hint=None):
    spec = {"event": event}
    if when is not None:
        spec["when"] = when
    if doc_ref is not None:
        spec["doc_ref"] = doc_ref
    return publish_workflow(ds, workflow_key=key, name=f"流程{key}",
                            nodes=nodes or _nodes(), trigger_kind="event",
                            trigger_expr=json.dumps(spec, ensure_ascii=False))


def _runs(ds):
    return list_run_tasks


def _count(ds, table, where="", params=()):
    sql = f"SELECT COUNT(*) FROM {table}"
    if where:
        sql += f" WHERE {where}"
    return ds.execute(sql, params).fetchone()[0]


def _run_rows(ds):
    """Run 行投影。`doc_ref` 不在列上 —— 按 spec §5.3 存于 `meta.doc_ref`。"""
    rows = ds.execute(
        "SELECT id, workflow_key, workflow_version, trigger_kind, inputs, meta "
        "FROM workflow_runs ORDER BY created_at, id").fetchall()
    projected = []
    for r in rows:
        meta = _tds.loads_json(r[5]) if r[5] else {}
        projected.append({"id": r[0], "workflow_key": r[1],
                          "workflow_version": r[2], "trigger_kind": r[3],
                          "inputs": r[4], "doc_ref": meta.get("doc_ref")})
    return projected


def _set_status(ds, task_id, status):
    """预置任务状态（仅测试用；平台内部表无 Factory）。"""
    with ds.transaction():
        ds.execute("UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                   (status, _now(), task_id))


# ─────────────────────────────────────────────────────────────────────────────
# 1. 定义期：解析与校验
# ─────────────────────────────────────────────────────────────────────────────

class TestParseTriggerExpr:

    def test_non_event_kinds_pass_through(self):
        """TC-WFT-001: manual / api 不解释 expr（schedule 已升为需 cron 的独立契约）"""
        for kind in ("manual", "api"):
            spec = parse_trigger_expr(kind, "")
            assert spec.kind == kind
            assert spec.is_event is False
            assert spec.event_name == ""

    def test_schedule_requires_cron(self):
        """TC-WFT-001b: schedule 必须声明含非空 cron 的 JSON 对象"""
        spec = parse_trigger_expr("schedule", _expr(cron="0 3 * * *"))
        assert spec.kind == "schedule"
        assert spec.is_schedule is True
        assert spec.cron == "0 3 * * *"

    @pytest.mark.parametrize("raw, code", [
        ("", "TRIGGER_EXPR_MISSING"),
        ("   ", "TRIGGER_EXPR_MISSING"),
        ("not-json", "TRIGGER_EXPR_NOT_JSON"),
        ("[1, 2]", "TRIGGER_EXPR_NOT_OBJECT"),
        ('{"when": "x == 1"}', "TRIGGER_CRON_MISSING"),
        ('{"cron": "   "}', "TRIGGER_CRON_MISSING"),
        ('{"cron": 5}', "TRIGGER_CRON_MISSING"),
        ('{"cron": "0 3 * *"}', "TRIGGER_CRON_INVALID"),
        ('{"cron": "* * * * * *"}', "TRIGGER_CRON_INVALID"),
        ('{"cron": "bad expr here"}', "TRIGGER_CRON_INVALID"),
    ])
    def test_schedule_invalid_expr_rejected(self, raw, code):
        """TC-WFT-001c: schedule 非法 trigger_expr 的 finding code 逐项对位"""
        with pytest.raises(Exception) as exc:
            parse_trigger_expr("schedule", raw)
        assert exc.value.findings[0].code == code

    def test_event_minimal(self):
        """TC-WFT-002: 只声明 event 名即可"""
        spec = parse_trigger_expr(TRIGGER_EVENT, _expr(event=EVENT))
        assert spec == TriggerSpec(kind=TRIGGER_EVENT, event_name=EVENT)

    def test_event_full(self):
        """TC-WFT-003: when / doc_ref 被解析"""
        spec = parse_trigger_expr(
            TRIGGER_EVENT,
            _expr(event=EVENT, when="status == 'shipped'", doc_ref="order_no"))
        assert spec.event_name == EVENT
        assert spec.condition == "status == 'shipped'"
        assert spec.doc_ref_field == "order_no"

    def test_unknown_kind_rejected(self):
        """TC-WFT-004: 未知 kind → TRIGGER_KIND_INVALID"""
        with pytest.raises(Exception) as exc:
            parse_trigger_expr("bogus", "")
        assert exc.value.findings[0].code == "TRIGGER_KIND_INVALID"

    @pytest.mark.parametrize("raw, code", [
        ("", "TRIGGER_EXPR_MISSING"),
        ("   ", "TRIGGER_EXPR_MISSING"),
        ("not-json", "TRIGGER_EXPR_NOT_JSON"),
        ("[1, 2]", "TRIGGER_EXPR_NOT_OBJECT"),
        ('{"when": "x == 1"}', "TRIGGER_EVENT_NAME_MISSING"),
        ('{"event": "   "}', "TRIGGER_EVENT_NAME_MISSING"),
        ('{"event": "e", "when": 123}', "TRIGGER_WHEN_INVALID"),
        ('{"event": "e", "when": "__import__(\'os\')"}', "TRIGGER_WHEN_INVALID"),
        ('{"event": "e", "doc_ref": 9}', "TRIGGER_DOC_REF_INVALID"),
    ])
    def test_invalid_trigger_expr_rejected(self, raw, code):
        """TC-WFT-005: 非法 trigger_expr 的 finding code 逐项对位"""
        with pytest.raises(Exception) as exc:
            parse_trigger_expr(TRIGGER_EVENT, raw)
        assert exc.value.findings[0].code == code

    def test_whitelisted_condition_forms_accepted(self):
        """TC-WFT-006: 白名单条件形态（比较 / in / and / not）均可解析"""
        for when in ("status == 'shipped'", "status in ['a', 'b']",
                     "qty > 1 and status == 'x'", "not status == 'x'"):
            spec = parse_trigger_expr(TRIGGER_EVENT, _expr(event=EVENT, when=when))
            assert spec.condition == when


# ─────────────────────────────────────────────────────────────────────────────
# 2. 匹配
# ─────────────────────────────────────────────────────────────────────────────

class TestMatching:

    def test_event_name_equality(self):
        """TC-WFT-010: 事件名不等 → 不命中"""
        expr = _expr(event=EVENT)
        assert matches_event(TRIGGER_EVENT, expr, EVENT, {}) is True
        assert matches_event(TRIGGER_EVENT, expr, "other_event", {}) is False

    def test_non_event_kind_never_matches(self):
        """TC-WFT-011: manual 定义不参与事件匹配"""
        assert matches_event("manual", "", EVENT, {}) is False

    def test_condition_gate(self):
        """TC-WFT-012: when 条件不满足 → 不命中"""
        expr = _expr(event=EVENT, when="status == 'shipped'")
        assert matches_event(TRIGGER_EVENT, expr, EVENT, {"status": "shipped"}) is True
        assert matches_event(TRIGGER_EVENT, expr, EVENT, {"status": "created"}) is False

    def test_condition_empty_hits(self):
        """TC-WFT-013: 无 when → 恒命中"""
        assert condition_matches("", {"any": 1}) is True

    def test_condition_fail_closed_on_non_dict(self):
        """TC-WFT-014: payload 非对象 → 不命中（fail-closed）"""
        assert condition_matches("status == 'x'", None) is False
        assert condition_matches("status == 'x'", "raw") is False

    def test_condition_missing_field_is_false(self):
        """TC-WFT-015: payload 缺字段 → 条件为假（不抛错）"""
        assert condition_matches("status == 'shipped'", {}) is False


# ─────────────────────────────────────────────────────────────────────────────
# 3. 唤起（核心）
# ─────────────────────────────────────────────────────────────────────────────

class TestStartRunsForEvent:

    def test_matching_event_starts_one_run(self, ds):
        """TC-WFT-020: 命中 → 恰一个 Run，且克隆任务"""
        _publish_event_workflow(ds)
        started = start_runs_for_event(ds, event_name=EVENT,
                                       payload={"order_no": "ORD-1"})
        assert len(started) == 1
        assert started[0]["workflow_key"] == "wf-out"
        assert started[0]["trigger_kind"] == "event"
        assert len(list_run_tasks(ds, started[0]["run_id"])) == 2

    def test_non_matching_event_starts_none(self, ds):
        """TC-WFT-021: 事件名不匹配 → 不起流程"""
        _publish_event_workflow(ds)
        assert start_runs_for_event(ds, event_name="other", payload={}) == []
        assert _run_rows(ds) == []

    def test_condition_filters_out(self, ds):
        """TC-WFT-022: 条件不满足 → 不起流程"""
        _publish_event_workflow(ds, when="status == 'shipped'")
        assert start_runs_for_event(ds, event_name=EVENT,
                                    payload={"status": "created"}) == []
        started = start_runs_for_event(ds, event_name=EVENT,
                                       payload={"status": "shipped"})
        assert len(started) == 1

    def test_doc_ref_taken_from_payload_field(self, ds):
        """TC-WFT-023: doc_ref 字段声明 → Run 与克隆任务都带上业务键"""
        _publish_event_workflow(ds, doc_ref="order_no")
        started = start_runs_for_event(ds, event_name=EVENT,
                                       payload={"order_no": "ORD-7", "status": "x"})
        run_rows = _run_rows(ds)
        assert run_rows[0]["doc_ref"] == "ORD-7"
        tasks = list_run_tasks(ds, started[0]["run_id"])
        assert {t["doc_ref"] for t in tasks} == {"ORD-7"}

    def test_no_doc_ref_declaration_leaves_it_empty(self, ds):
        """TC-WFT-024: 未声明 doc_ref → Run.doc_ref 为空（不猜测）"""
        _publish_event_workflow(ds)
        start_runs_for_event(ds, event_name=EVENT, payload={"order_no": "ORD-7"})
        assert _run_rows(ds)[0]["doc_ref"] is None

    def test_payload_becomes_run_inputs(self, ds):
        """TC-WFT-025: Run inputs = 事件载荷（触发对象快照）"""
        _publish_event_workflow(ds)
        payload = {"order_no": "ORD-9", "quantity": 3}
        start_runs_for_event(ds, event_name=EVENT, payload=payload)
        run_row = _run_rows(ds)[0]
        assert _tds.loads_json(run_row["inputs"]) == payload

    def test_app_id_propagated_to_tasks(self, ds):
        """TC-WFT-026: app_id 透传到克隆任务（A8 行级可见性）"""
        _publish_event_workflow(ds)
        started = start_runs_for_event(ds, event_name=EVENT, payload={},
                                       app_id="tms")
        tasks = list_run_tasks(ds, started[0]["run_id"])
        assert {t["app_id"] for t in tasks} == {"tms"}

    def test_multiple_matching_workflows_each_start(self, ds):
        """TC-WFT-027: 多个定义订阅同一事件 → 各自起 Run（按 key 升序）"""
        _publish_event_workflow(ds, key="wf-a")
        _publish_event_workflow(ds, key="wf-b")
        _publish_event_workflow(ds, key="wf-c", event="other")
        started = start_runs_for_event(ds, event_name=EVENT, payload={})
        assert [s["workflow_key"] for s in started] == ["wf-a", "wf-b"]

    def test_only_latest_version_is_scanned(self, ds):
        """TC-WFT-028: 只扫最新版 —— v2 的条件生效，v1 不再被扫"""
        _publish_event_workflow(ds, when="status == 'shipped'")
        # v2：改为无条件命中（内容变更 → 新版本）
        _publish_event_workflow(ds, when=None)
        started = start_runs_for_event(ds, event_name=EVENT,
                                       payload={"status": "created"})
        assert len(started) == 1
        assert started[0]["workflow_version"] == 2

    def test_manual_workflow_not_scanned(self, ds):
        """TC-WFT-029: manual 定义不出现在事件扫描里"""
        publish_workflow(ds, workflow_key="wf-m", name="手动", nodes=_nodes(),
                         trigger_kind="manual")
        assert start_runs_for_event(ds, event_name=EVENT, payload={}) == []


# ─────────────────────────────────────────────────────────────────────────────
# 4. 同一契约 + 幂等（复用 event_consumer）
# ─────────────────────────────────────────────────────────────────────────────

class TestHandlerContract:

    def test_build_event_handler_shape(self, ds):
        """TC-WFT-040: build_event_handler 返回 handle(data_source, payload)"""
        handler = build_event_handler(EVENT)
        assert callable(handler)
        assert handler.__name__ == "handle"

    def test_handler_starts_run_and_reports(self, ds):
        """TC-WFT-041: handler 直接调用 → 唤起并回执 run_id 列表"""
        _publish_event_workflow(ds)
        result = handle_task_trigger_event(ds, {"order_no": "ORD-1"},
                                           event_name=EVENT)
        assert result["event_name"] == EVENT
        assert result["count"] == 1
        assert len(result["started"]) == 1

    def test_handler_requires_event_name(self, ds):
        """TC-WFT-042: 未接线 event_name → 运行期报错（接线错误，非静默）"""
        with pytest.raises(WorkflowTriggerError):
            handle_task_trigger_event(ds, {}, event_name="")
        with pytest.raises(WorkflowTriggerError):
            handle_task_trigger_event(ds, {}, event_name="   ")

    def test_consume_event_idempotent_single_run(self, ds):
        """TC-WFT-043: 经 consume_event 消费后，同一幂等键重投不再起第二个 Run"""
        from meta.core.event_consumer import consume_event

        _publish_event_workflow(ds)
        handler = build_event_handler(EVENT)
        payload = {"order_no": "ORD-1", "status": "shipped"}

        first = consume_event(ds, consumer_app="tms", event_name=EVENT,
                              idempotency_key="ORD-1", payload=payload,
                              handler=handler, event_id="evt-1")
        second = consume_event(ds, consumer_app="tms", event_name=EVENT,
                               idempotency_key="ORD-1", payload=payload,
                               handler=handler, event_id="evt-2")

        assert first["status"] == "consumed"
        assert second["status"] == "duplicate"
        assert _count(ds, "workflow_runs") == 1, "重复投递起了第二个 Run"
        assert _count(ds, "consumed_events") == 1

    def test_consume_event_distinct_keys_start_distinct_runs(self, ds):
        """TC-WFT-044: 幂等只针对同一键 —— 不同业务键各自起 Run"""
        from meta.core.event_consumer import consume_event

        _publish_event_workflow(ds)
        handler = build_event_handler(EVENT)
        for key in ("ORD-1", "ORD-2"):
            consume_event(ds, consumer_app="tms", event_name=EVENT,
                          idempotency_key=key,
                          payload={"order_no": key}, handler=handler)
        assert _count(ds, "workflow_runs") == 2

    def test_handler_failure_rolls_back_run_and_mark(self, ds):
        """TC-WFT-045: 消费事务内起 Run 失败 → Run 与去重标记一并回滚（不毒化幂等键）"""
        from meta.core.event_consumer import consume_event

        # 命中事件但引用不存在的 workflow（通过删除定义行模拟运行期失败）：
        # 这里用「定义不存在」以外的路径 —— 直接构造非法 trigger_expr 不可行
        # （发布期已拦），故改注入一个会抛错的 handler 包装来验证事务性。
        def _boom(data_source, payload):
            handle_task_trigger_event(data_source, payload, event_name=EVENT)
            raise RuntimeError("C3_FAIL_MARKER: 模拟后续处理失败")

        _publish_event_workflow(ds)
        with pytest.raises(RuntimeError):
            consume_event(ds, consumer_app="tms", event_name=EVENT,
                          idempotency_key="ORD-1", payload={"order_no": "ORD-1"},
                          handler=_boom)
        assert _count(ds, "workflow_runs") == 0, "Run 未随事务回滚"
        assert _count(ds, "consumed_events") == 0, "去重标记未随事务回滚"


# ═════════════════════════════════════════════════════════════════════════════
# 来源: test_workflow_inputs_injection.py
# S2 接缝：`outputs → inputs` 注入（spec §9.3.13 S2）。
#
# 覆盖:
# - 整值占位保留原类型（list/dict），字符串内嵌占位按 str() 拼接
# - `run.inputs.<path>` 在首节点生效
# - 缺失路径 → 不提升、保持 pending、blocked_reasons 给出路径
# - 发布期引用非直接上游 / 语法非法 → INPUT_TEMPLATE_INVALID
# - advance 重复调用幂等
# ═════════════════════════════════════════════════════════════════════════════

WF_KEY = "wf-s2"


@pytest.fixture()
def ii_ds(tmp_path):
    source = _tds.new_compat_conn()
    with source.transaction():
        ensure_task_tables(source)
        ensure_task_event_tables(source)
    yield source


def _publish(ii_ds, *, template, inputs=None, key=WF_KEY):
    nodes = [
        {"node_id": "n1", "title": "建单", "step_number": 1,
         "executor_type": "human"},
        {"node_id": "n2", "title": "收货", "step_number": 2,
         "executor_type": "human",
         "meta": {"inputs_template": template}},
    ]
    edges = [{"from": "n1", "to": "n2", "when": "done"}]
    publish_workflow(ii_ds, workflow_key=key, name="S2 流程", nodes=nodes, edges=edges)
    return start_run(ii_ds, workflow_key=key, inputs=inputs)


def _mark_done(ii_ds, task_id, outputs):
    ii_ds.update("tasks", task_id, {
        "status": "done", "outputs": json.dumps(outputs, ensure_ascii=False),
    })


def _read_task(ii_ds, task_id):
    rows = ii_ds.execute("SELECT status, inputs FROM tasks WHERE id = ?",
                         (task_id,)).fetchall()
    status, inputs = rows[0]
    return status, (_tds.loads_json(inputs) if inputs else None)


class TestInputsInjection:

    def test_injects_upstream_outputs_and_run_inputs(self, ii_ds):
        run = _publish(ii_ds, template={
            "edge_ids": "{{n1.outputs.edge_ids}}",
            "order_no": "{{run.inputs.order_no}}",
            "note": "doc-{{n1.outputs.doc_id}}",
            "keep": 3,
        }, inputs={"order_no": "SO-1"})
        _mark_done(ii_ds, run["task_ids"]["n1"],
                   {"edge_ids": ["e1", "e2"], "doc_id": "T-9"})

        result = advance_run(ii_ds, run["run_id"])

        n2 = run["task_ids"]["n2"]
        assert n2 in result["promoted"]
        status, inputs = _read_task(ii_ds, n2)
        assert status == "ready"
        assert inputs == {
            "edge_ids": ["e1", "e2"],
            "order_no": "SO-1",
            "note": "doc-T-9",
            "keep": 3,
        }
        assert isinstance(inputs["edge_ids"], list)

    def test_unresolved_path_keeps_pending(self, ii_ds):
        run = _publish(ii_ds, template={"x": "{{n1.outputs.missing}}"})
        _mark_done(ii_ds, run["task_ids"]["n1"], {})

        result = advance_run(ii_ds, run["run_id"])

        n2 = run["task_ids"]["n2"]
        assert result["promoted"] == []
        assert n2 in result["blocked"]
        assert result["blocked_reasons"][n2] == (
            "INPUT_TEMPLATE_UNRESOLVED:n1.outputs.missing")
        status, inputs = _read_task(ii_ds, n2)
        assert status == "pending"
        assert inputs is None

    def test_first_node_template_uses_run_inputs(self, ii_ds):
        nodes = [{"node_id": "n1", "title": "首节点", "step_number": 1,
                  "executor_type": "human",
                  "meta": {"inputs_template": {
                      "order_no": "{{run.inputs.order_no}}"}}}]
        publish_workflow(ii_ds, workflow_key="wf-s2-first", name="首节点流程",
                         nodes=nodes, edges=[])
        run = start_run(ii_ds, workflow_key="wf-s2-first",
                        inputs={"order_no": "SO-7"})

        result = advance_run(ii_ds, run["run_id"])

        assert result["promoted"] == [run["task_ids"]["n1"]]
        status, inputs = _read_task(ii_ds, run["task_ids"]["n1"])
        assert status == "ready"
        assert inputs == {"order_no": "SO-7"}

    def test_advance_is_idempotent(self, ii_ds):
        run = _publish(ii_ds, template={"edge_ids": "{{n1.outputs.edge_ids}}"})
        _mark_done(ii_ds, run["task_ids"]["n1"], {"edge_ids": ["e1"]})

        first = advance_run(ii_ds, run["run_id"])
        second = advance_run(ii_ds, run["run_id"])

        assert first["promoted"] == [run["task_ids"]["n2"]]
        assert second["promoted"] == []
        _, inputs = _read_task(ii_ds, run["task_ids"]["n2"])
        assert inputs == {"edge_ids": ["e1"]}

    def test_publish_rejects_non_upstream_ref(self, ii_ds):
        nodes = [
            {"node_id": "n1", "title": "A", "step_number": 1},
            {"node_id": "n2", "title": "B", "step_number": 2},
            {"node_id": "n3", "title": "C", "step_number": 3,
             "meta": {"inputs_template": {"x": "{{n1.outputs.x}}"}}},
        ]
        edges = [{"from": "n1", "to": "n2", "when": "done"},
                 {"from": "n2", "to": "n3", "when": "done"}]

        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ii_ds, workflow_key="wf-s2-bad", name="非法引用",
                             nodes=nodes, edges=edges)

        assert any(f.code == "INPUT_TEMPLATE_INVALID" for f in exc.value.findings)

    def test_publish_rejects_invalid_syntax(self, ii_ds):
        nodes = [
            {"node_id": "n1", "title": "A", "step_number": 1},
            {"node_id": "n2", "title": "B", "step_number": 2,
             "meta": {"inputs_template": {"x": "{{n1.outputs}}"}}},
        ]
        edges = [{"from": "n1", "to": "n2", "when": "done"}]

        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ii_ds, workflow_key="wf-s2-syntax", name="非法语法",
                             nodes=nodes, edges=edges)

        assert any(f.code == "INPUT_TEMPLATE_INVALID" for f in exc.value.findings)