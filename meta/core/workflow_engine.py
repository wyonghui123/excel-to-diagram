# -*- coding: utf-8 -*-
"""[C1/C4] 编排实例层引擎 —— Run 实例化 / 依赖求值 / 进度派生 / 受控转移

职责:
- `start_run()`: 取定义版本 → 写 `workflow_runs`（含 `definition_snapshot` 深拷贝）
  → 按节点克隆 `tasks`（`status='pending'`，`deps` 由 `edges` 生成）
- `advance_run()`: 对 `pending` 任务求值 deps，满足则 `pending→ready`
  （复用 A2 状态机守卫 + A3 事件账落账）
- `run_progress()`: Run 进度**派生**聚合（`workflow_runs` 刻意无状态列，§3.2）
- `skip_task()` / `compensate_task()`（C4）: 定义层「动态」的两个受控转移 ——
  跳过（`ready→skipped`，条件边判定为否）与补偿（新建补偿任务 + 业务红字链路，
  对齐 Oracle `REFERENCE_STEP_INSTANCE_ID`；§3.3 定律 1）

纪律:
- `definition_snapshot` 必须**深拷贝**（json round-trip）—— 否则后续发布新版本会
  经共享引用污染在途 Run
- 状态只挂实例：Run 无状态列；任务状态是唯一状态列，且只经状态机迁移
- 本模块不碰 Flask / BO registry

边界（本模块不做）:
- `inputs_template` 只做点路径取值（`run.inputs` / 直接上游 `outputs`），
  不做表达式运算 / 函数调用
- 任务的实际执行（executor 分派）—— 归 A5/A4
- 补偿的**业务红字**执行：任务不写对象表（B4 写权单通道），`compensate_task()`
  只携带 `bo_action` 声明，真正调用归 B 系列 / E6 三档冲销
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from meta.core.task_event_schema import record_task_event, record_transition
from meta.core.task_schema import (
    TASK_STATUSES,
    TASK_TABLE,
    WORKFLOW_RUN_TABLE,
)
from meta.core.task_state_machine import TransitionContext, require_transition
from meta.core.task_hold import stop_hold_codes
from meta.core.workflow_definition import incoming_edges, parse_ref_expr
from meta.core.workflow_store import load_definition
from meta.core.coercion import now_iso

#: Run 派生状态口径（非 DB 列）
RUN_STATUSES = ("empty", "pending", "in_progress", "done", "failed")

#: 派生「全流程完成」可接受的终态
_TERMINAL_OK = ("done", "skipped", "cancelled")

#: 派生「进行中」的状态集合
_RUNNING = ("ready", "claimed", "in_progress", "waiting_approval", "blocked")

#: 输入模板占位符（S2）：`{{run.inputs.<path>}}` / `{{<node_id>.outputs.<path>}}`
_TEMPLATE_TOKEN = re.compile(r"\{\{(.*?)\}\}")

def _tenant_scoped_columns(data_source, table, columns):
    """[租户模型 P2] 原生 INSERT 的列扩展：表有 tenant_id 列时追加该列。"""
    cols = list(columns)
    try:
        from meta.core.tenant_sql_guard import has_tenant_column

        if has_tenant_column(data_source, table):
            cols.append('tenant_id')
    except Exception:  # noqa: BLE001 —— 探针失败保持原列集
        pass
    return cols


def _tenant_scoped_values(data_source, table, values):
    """[租户模型 P2] 原生 INSERT 的值扩展：与 ``_tenant_scoped_columns`` 对齐。"""
    vals = tuple(values)
    try:
        from meta.core.tenant_context import current_tenant_id
        from meta.core.tenant_sql_guard import has_tenant_column

        if has_tenant_column(data_source, table):
            return vals + (current_tenant_id(),)
    except Exception:  # noqa: BLE001 —— 探针失败按原值集写入
        pass
    return vals


_RUN_COLUMNS = (
    "id", "workflow_id", "workflow_key", "workflow_version", "name",
    "trigger_kind", "definition_snapshot", "variables", "inputs", "outputs",
    "created_by", "created_at", "started_at", "finished_at", "meta", "updated_at",
    "idempotency_key",
)

_TASK_COLUMNS = (
    "id", "code", "title", "description", "type", "status", "priority", "app_id",
    "executor_type", "executor_assignee", "executor_candidates", "assign_policy",
    "executor_config", "executor_fallback", "claim_timeout_seconds",
    "timeout_seconds", "retry_policy", "due_at", "sla", "parent_task_id",
    "workflow_run_id", "workflow_node_id", "deps", "inputs", "inputs_schema",
    "outputs", "outputs_schema", "acceptance", "attempt", "trace_id",
    "agent_session_id", "doc_ref", "line_refs", "created_by", "created_at",
    "started_at", "finished_at", "fail_reason", "meta", "updated_at",
)

_RUN_JSON = ("definition_snapshot", "variables", "inputs", "outputs", "meta")
_TASK_JSON = (
    "executor_candidates", "executor_config", "executor_fallback", "retry_policy",
    "deps", "inputs", "inputs_schema", "outputs", "outputs_schema", "acceptance",
    "sla", "line_refs", "meta",
)


class WorkflowEngineError(RuntimeError):
    """Run 实例化 / 推进失败。"""


def _json_text(value: Any) -> Optional[str]:
    if value is None or value == "" or value == [] or value == {}:
        return None
    if isinstance(value, str):
        try:
            json.loads(value)
            return value
        except ValueError:
            return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, default=str)


def _deep_copy(value: Any) -> Any:
    """json round-trip 深拷贝（快照隔离，杜绝共享引用污染）。"""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _decode(record: Dict[str, Any], json_columns: Sequence[str]) -> Dict[str, Any]:
    for key in json_columns:
        raw = record.get(key)
        if isinstance(raw, str) and raw:
            try:
                record[key] = json.loads(raw)
            except json.JSONDecodeError:
                pass
    return record


def _select(data_source, sql: str, params: tuple, json_columns: Sequence[str]):
    cursor = data_source.execute(sql, params)
    return [_decode({col[0]: value for col, value in zip(cursor.description, row)},
                    json_columns)
            for row in cursor.fetchall()]


# ─────────────────────────────────────────────────────────────────────────────
# 读取
# ─────────────────────────────────────────────────────────────────────────────

def get_run(data_source, run_id: str) -> Optional[Dict[str, Any]]:
    rows = _select(data_source,
                   f"SELECT {', '.join(_RUN_COLUMNS)} FROM {WORKFLOW_RUN_TABLE} "
                   "WHERE id = ?", (run_id,), _RUN_JSON)
    return rows[0] if rows else None


def find_run_by_idempotency_key(data_source, idempotency_key: str
                                ) -> Optional[Dict[str, Any]]:
    """按幂等键查既有 Run（S4：重复事件直接复用，不再实例化）。"""
    if not idempotency_key:
        return None
    rows = _select(data_source,
                   f"SELECT {', '.join(_RUN_COLUMNS)} FROM {WORKFLOW_RUN_TABLE} "
                   "WHERE idempotency_key = ? LIMIT 1",
                   (idempotency_key,), _RUN_JSON)
    return rows[0] if rows else None


def _started_view(data_source, run: Dict[str, Any]) -> Dict[str, Any]:
    """把既有 Run 行还原成 `start_run()` 同形返回值（幂等重放路径）。"""
    tasks = list_run_tasks(data_source, run["id"])
    node_task_ids = {
        task["workflow_node_id"]: task["id"]
        for task in tasks if task.get("workflow_node_id")
    }
    return {"run_id": run["id"], "workflow_key": run.get("workflow_key", ""),
            "workflow_version": run.get("workflow_version"),
            "trigger_kind": run.get("trigger_kind", ""),
            "task_ids": node_task_ids, "task_count": len(tasks)}


def list_run_tasks(data_source, run_id: str) -> List[Dict[str, Any]]:
    """Run 内全部任务（按定义顺序：主干 step_number → node_id）。"""
    return _select(data_source,
                   f"SELECT {', '.join(_TASK_COLUMNS)} FROM {TASK_TABLE} "
                   "WHERE workflow_run_id = ? ORDER BY id ASC", (run_id,), _TASK_JSON)


def run_progress(data_source, run_id: str) -> Dict[str, Any]:
    """Run 进度派生聚合（Run 无状态列 —— 派生而非双写）。"""
    rows = data_source.execute(
        f"SELECT status, COUNT(*) FROM {TASK_TABLE} WHERE workflow_run_id = ? "
        "GROUP BY status", (run_id,)).fetchall()
    counts = {status: 0 for status in TASK_STATUSES}
    for status, count in rows:
        counts[status] = int(count)
    total = sum(counts.values())
    failed = counts.get("failed", 0) + counts.get("dead", 0)
    ok = sum(counts.get(s, 0) for s in _TERMINAL_OK)

    if total == 0:
        derived = "empty"
    elif failed:
        derived = "failed"
    elif ok == total:
        derived = "done"
    elif any(counts.get(s, 0) for s in _RUNNING):
        derived = "in_progress"
    else:
        derived = "pending"
    return {"run_id": run_id, "total": total, "counts": counts, "status": derived}


# ─────────────────────────────────────────────────────────────────────────────
# 实例化
# ─────────────────────────────────────────────────────────────────────────────

def start_run(
    data_source,
    *,
    workflow_key: str,
    version: Optional[int] = None,
    name: str = "",
    inputs: Any = None,
    variables: Any = None,
    trigger_kind: str = "manual",
    doc_ref: str = "",
    line_refs: Any = None,
    app_id: str = "",
    created_by: str = "",
    idempotency_key: str = "",
) -> Dict[str, Any]:
    """按定义版本实例化一个 Run（定义快照 + 节点克隆为任务）。

    S4 幂等：`idempotency_key` 非空且已存在同键 Run 时，直接返回既有 Run
    （不新建版本快照 / 任务），配合 `workflow_runs.uq_run_idempotency` 兜底。

    Raises:
        WorkflowEngineError: 定义为空 / 版本不存在（后者由 store 抛 WorkflowStoreError）
    """
    if idempotency_key:
        existing = find_run_by_idempotency_key(data_source, idempotency_key)
        if existing is not None:
            return _started_view(data_source, existing)

    definition = load_definition(data_source, workflow_key, version)
    workflow = definition["workflow"]
    nodes = definition["nodes"]
    edges = definition["edges"]
    if not nodes:
        raise WorkflowEngineError(
            f"Workflow '{workflow_key}' v{workflow['version']} 无节点，无法实例化")

    run_id = uuid.uuid4().hex
    ts = now_iso()
    node_to_task = {node["node_id"]: uuid.uuid4().hex for node in nodes}
    incoming = incoming_edges(nodes, edges)
    snapshot = _deep_copy({"workflow": workflow, "nodes": nodes, "edges": edges})
    run_meta: Dict[str, Any] = {}
    if doc_ref:
        run_meta["doc_ref"] = doc_ref
    if line_refs is not None:
        run_meta["line_refs"] = _deep_copy(line_refs)

    with data_source.transaction():
        run_columns = _tenant_scoped_columns(
            data_source, WORKFLOW_RUN_TABLE, _RUN_COLUMNS)
        data_source.execute(
            f"INSERT INTO {WORKFLOW_RUN_TABLE} ({', '.join(run_columns)}) "
            f"VALUES ({', '.join('?' for _ in run_columns)})",
            _tenant_scoped_values(data_source, WORKFLOW_RUN_TABLE, (
                run_id, workflow["id"], workflow["workflow_key"],
                workflow["version"], name or workflow["name"], trigger_kind,
                _json_text(snapshot), _json_text(variables), _json_text(inputs),
                None, created_by or None, ts, ts, None,
                _json_text(run_meta or None), ts,
                idempotency_key or None,
            )),
        )

        for node in nodes:
            node_id = node["node_id"]
            deps = [
                {"task_id": node_to_task[edge["from"]], "when": edge["when"]}
                for edge in incoming.get(node_id, [])
                if edge["from"] in node_to_task
            ]
            task_id = node_to_task[node_id]
            task_columns = _tenant_scoped_columns(
                data_source, TASK_TABLE, _TASK_COLUMNS)
            data_source.execute(
                f"INSERT INTO {TASK_TABLE} ({', '.join(task_columns)}) "
                f"VALUES ({', '.join('?' for _ in task_columns)})",
                _tenant_scoped_values(data_source, TASK_TABLE, (
                    task_id, None, node["title"], node.get("description"),
                    node.get("type") or "story", "pending",
                    node.get("priority") or "P2", app_id or None,
                    node["executor_type"], node.get("executor_assignee"),
                    _json_text(node.get("executor_candidates")),
                    node.get("assign_policy") or "direct",
                    _json_text(node.get("executor_config")),
                    _json_text(node.get("executor_fallback")),
                    node.get("claim_timeout_seconds", 300),
                    node.get("timeout_seconds"), _json_text(node.get("retry_policy")),
                    None, _json_text(node.get("sla")), None,
                    run_id, node_id, _json_text(deps), None,
                    _json_text(node.get("inputs_schema")), None,
                    _json_text(node.get("outputs_schema")),
                    _json_text(node.get("acceptance")), 1, None, None,
                    doc_ref or None, _json_text(line_refs), created_by or None, ts, None, None,
                    None, _json_text(node.get("meta")), ts,
                )),
            )
            record_task_event(
                data_source, task_id=task_id, event_type="created",
                actor=created_by, actor_kind="human" if created_by else "system",
                payload={"workflow_run_id": run_id, "node_id": node_id,
                         "trigger_kind": trigger_kind},
                doc_ref=doc_ref, workflow_run_id=run_id, occurred_at=ts,
            )

    return {"run_id": run_id, "workflow_key": workflow["workflow_key"],
            "workflow_version": workflow["version"], "trigger_kind": trigger_kind,
            "task_ids": node_to_task, "task_count": len(node_to_task)}


# ─────────────────────────────────────────────────────────────────────────────
# 推进（依赖求值）
# ─────────────────────────────────────────────────────────────────────────────

def deps_satisfied(deps: Any, status_by_task_id: Dict[str, str]) -> bool:
    """AND 语义求值 deps（fail-closed：未知 when / 未知任务一律不满足）。

    `when` 值域见 `workflow_definition.WHEN_VALUES`；未声明按 `done`。
    """
    if not deps:
        return True
    if not isinstance(deps, (list, tuple)):
        return False
    for dep in deps:
        if not isinstance(dep, dict):
            return False
        actual = status_by_task_id.get(dep.get("task_id") or "")
        want = dep.get("when") or "done"
        if want == "done":
            ok = actual == "done"
        elif want == "skipped":
            ok = actual == "skipped"
        elif want == "done_or_skipped":
            ok = actual in ("done", "skipped")
        elif want == "failed":
            ok = actual == "failed"
        else:
            ok = False
        if not ok:
            return False
    return True


def _resolve_path(root: Any, path: str):
    """按点路径取值（dict 键 / list 下标）；缺失返回 (False, None)。"""
    current = root
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _resolve_ref(ref, run_inputs: Dict[str, Any],
                 outputs_by_node: Dict[str, Any]):
    """解析一个引用 → `(True, value)` / `(False, 缺失路径标签)`。"""
    if ref is None:
        return False, "INPUT_TEMPLATE_INVALID"
    node_id, path = ref
    if node_id is None:
        label = "run.inputs.{0}".format(path)
        ok, value = _resolve_path(run_inputs, path)
        return (True, value) if ok else (False, label)
    label = "{0}.outputs.{1}".format(node_id, path)
    if node_id not in outputs_by_node:
        return False, label
    ok, value = _resolve_path(outputs_by_node.get(node_id) or {}, path)
    return (True, value) if ok else (False, label)


def _resolve_inputs_template(template: Dict[str, Any],
                             run_inputs: Dict[str, Any],
                             outputs_by_node: Dict[str, Any]):
    """解析 `meta.inputs_template` → `(True, resolved)` / `(False, 缺失路径)`。

    整值占位保留原类型（list/dict），字符串内嵌占位按 `str()` 拼接。
    """
    resolved: Dict[str, Any] = {}
    for key, value in template.items():
        if not isinstance(value, str) or "{{" not in value:
            resolved[key] = value
            continue
        matches = list(_TEMPLATE_TOKEN.finditer(value))
        whole = len(matches) == 1 and matches[0].span() == (0, len(value))
        if whole:
            ok, result = _resolve_ref(parse_ref_expr(matches[0].group(1)),
                                      run_inputs, outputs_by_node)
            if not ok:
                return False, result
            resolved[key] = result
            continue
        chunks: List[str] = []
        cursor = 0
        for match in matches:
            chunks.append(value[cursor:match.start()])
            ok, result = _resolve_ref(parse_ref_expr(match.group(1)),
                                      run_inputs, outputs_by_node)
            if not ok:
                return False, result
            chunks.append(str(result))
            cursor = match.end()
        chunks.append(value[cursor:])
        resolved[key] = "".join(chunks)
    return True, resolved


def _promote_pending_tasks(data_source, tasks: List[Dict[str, Any]], *,
                           run_id: str, run_inputs: Dict[str, Any],
                           outputs_by_node: Dict[str, Any],
                           actor: str, actor_kind: str,
                           resolve_templates: bool = True) -> Dict[str, Any]:
    """把 deps 已满足的 `pending` 任务提升为 `ready`（幂等，可重复调用）。"""
    status_by_task_id = {t["id"]: t["status"] for t in tasks}
    promoted: List[str] = []
    blocked: List[str] = []
    blocked_reasons: Dict[str, str] = {}

    for task in tasks:
        if task["status"] != "pending":
            continue
        if not deps_satisfied(task.get("deps"), status_by_task_id):
            blocked.append(task["id"])
            continue

        # [P1-A] 步骤级 hold（pending 态）：有阻断性 hold 就不提升。
        # 判定只读 hold 事件（mode 随事件落盘），不读声明文件 —— D20。
        hold_codes = stop_hold_codes(data_source, task["id"])
        if hold_codes:
            blocked.append(task["id"])
            blocked_reasons[task["id"]] = "HOLD_ACTIVE:{0}".format(
                ",".join(hold_codes))
            continue

        meta = task.get("meta")
        template = meta.get("inputs_template") if isinstance(meta, dict) else None
        inputs_text: Optional[str] = None
        if resolve_templates and isinstance(template, dict) and template:
            ok, resolved = _resolve_inputs_template(
                template, run_inputs, outputs_by_node)
            if not ok:
                blocked.append(task["id"])
                blocked_reasons[task["id"]] = (
                    "INPUT_TEMPLATE_UNRESOLVED:{0}".format(resolved))
                continue
            inputs_text = _json_text(resolved)

        require_transition("pending", "ready",
                           TransitionContext(deps_satisfied=True, actor=actor,
                                             actor_kind=actor_kind))
        with data_source.transaction():
            if inputs_text is None:
                cursor = data_source.execute(
                    f"UPDATE {TASK_TABLE} SET status = ?, "
                    "started_at = COALESCE(started_at, ?), "
                    "updated_at = ? WHERE id = ? AND status = ?",
                    ("ready", now_iso(), now_iso(), task["id"], "pending"),
                )
            else:
                cursor = data_source.execute(
                    f"UPDATE {TASK_TABLE} SET status = ?, inputs = ?, "
                    "started_at = COALESCE(started_at, ?), "
                    "updated_at = ? WHERE id = ? AND status = ?",
                    ("ready", inputs_text, now_iso(), now_iso(),
                     task["id"], "pending"),
                )
            if cursor.rowcount == 0:      # 并发下已被提升 → 视为已推进
                continue
            record_transition(
                data_source, task_id=task["id"], from_status="pending",
                to_status="ready", actor=actor, actor_kind=actor_kind,
                reason="deps 满足，引擎提升", summary="pending → ready",
                doc_ref=task.get("doc_ref") or "",
                workflow_run_id=run_id, trace_id=task.get("trace_id") or "",
            )
        promoted.append(task["id"])
        status_by_task_id[task["id"]] = "ready"

    return {"run_id": run_id, "promoted": promoted, "blocked": blocked,
            "blocked_reasons": blocked_reasons}


def advance_run(data_source, run_id: str, *, actor: str = "engine",
                actor_kind: str = "system") -> Dict[str, Any]:
    """把 deps 已满足的 `pending` 任务提升为 `ready`（幂等：可重复调用）。

    S2：提升前按 `task.meta.inputs_template` 注入上游 outputs / run.inputs；
    解析失败不提升，保持 `pending` 并写 `blocked_reasons`。

    Returns:
        {"run_id", "promoted": [task_id...], "blocked": [task_id...],
         "blocked_reasons": {task_id: "INPUT_TEMPLATE_UNRESOLVED:<path>"}}
    """
    tasks = list_run_tasks(data_source, run_id)
    run = get_run(data_source, run_id)
    run_inputs = (run or {}).get("inputs") or {}
    outputs_by_node = {
        task["workflow_node_id"]: (task.get("outputs") or {})
        for task in tasks if task.get("workflow_node_id")
    }
    return _promote_pending_tasks(
        data_source, tasks, run_id=run_id, run_inputs=run_inputs,
        outputs_by_node=outputs_by_node, actor=actor, actor_kind=actor_kind)


def advance_doc(data_source, doc_ref: str, *, actor: str = "engine",
                actor_kind: str = "system") -> Dict[str, Any]:
    """按业务单据推进：提升该单据下 deps 已满足的 `pending` 任务为 `ready`。

    D-7：桥接任务没有 `workflow_run_id`，`advance_run` 覆盖不到；此入口按
    `doc_ref`（如 `work_order:21`）复用同一套 deps 求值与状态机校验。
    无 run 上下文，故不做 `inputs_template` 解析（桥接任务不声明模板）。
    """
    if not doc_ref:
        return {"run_id": "", "promoted": [], "blocked": [],
                "blocked_reasons": {}}
    tasks = _select(
        data_source,
        f"SELECT {', '.join(_TASK_COLUMNS)} FROM {TASK_TABLE} "
        "WHERE doc_ref = ? AND workflow_run_id IS NULL ORDER BY id ASC",
        (doc_ref,), _TASK_JSON)
    return _promote_pending_tasks(
        data_source, tasks, run_id="", run_inputs={}, outputs_by_node={},
        actor=actor, actor_kind=actor_kind, resolve_templates=False)



# ─────────────────────────────────────────────────────────────────────────────
# 受控转移（C4）：跳过 / 补偿
# ─────────────────────────────────────────────────────────────────────────────

#: 受控转移读取任务所需的列
_RECOVERY_COLUMNS = (
    "id", "title", "type", "priority", "status", "app_id", "executor_type",
    "executor_assignee", "executor_candidates", "assign_policy",
    "executor_config", "executor_fallback", "claim_timeout_seconds",
    "timeout_seconds", "retry_policy", "due_at", "sla", "workflow_run_id",
    "workflow_node_id", "doc_ref", "trace_id", "meta", "outputs",
)
_RECOVERY_JSON = ("executor_candidates", "executor_config", "executor_fallback",
                  "retry_policy", "sla", "meta", "outputs")


def _task_for_recovery(data_source, task_id: str) -> Optional[Dict[str, Any]]:
    rows = _select(
        data_source,
        f"SELECT {', '.join(_RECOVERY_COLUMNS)} FROM {TASK_TABLE} WHERE id = ?",
        (task_id,), _RECOVERY_JSON)
    return rows[0] if rows else None


def skip_task(
    data_source,
    task_id: str,
    *,
    actor: str = "engine",
    actor_kind: str = "system",
    reason: str = "",
) -> Dict[str, Any]:
    """受控转移「跳过」：`ready → skipped`（条件边判定为否），并传播到下游。

    唯一合法来源态是 `ready`（状态机只有 `ready→skipped`）。迁移经 A2
    `require_transition`（守卫 `edge_condition_failed`）+ A3 `record_transition`
    配对落账（TASK_EVENT + WORKLOG）。

    传播**复用** `advance_run()` 的 deps 求值（不写第二套级联）：`when=skipped` /
    `done_or_skipped` 的下游被提升为 `ready`，`when=done` 的下游保持 `pending`。

    Returns:
        {"task_id", "from_status", "status", "promoted": [task_id...]}

    Raises:
        WorkflowEngineError: 任务不存在 / 非 ready（结构或并发）
        TaskTransitionError: 状态机守卫未通过
    """
    task = _task_for_recovery(data_source, task_id)
    if task is None:
        raise WorkflowEngineError(f"任务不存在: {task_id}")

    require_transition("ready", "skipped", TransitionContext(
        edge_condition_satisfied=False, actor=actor, actor_kind=actor_kind))

    ts = now_iso()
    with data_source.transaction():
        cursor = data_source.execute(
            f"UPDATE {TASK_TABLE} SET status = ?, finished_at = COALESCE(finished_at, ?), "
            "updated_at = ? WHERE id = ? AND status = ?",
            ("skipped", ts, ts, task_id, "ready"),
        )
        if cursor.rowcount == 0:      # 并发/状态不符 → 回滚，不做半截迁移
            raise WorkflowEngineError(
                f"任务 {task_id} 当前状态非 ready（实际 {task['status']}），不能跳过")
        record_transition(
            data_source, task_id=task_id, from_status="ready", to_status="skipped",
            actor=actor, actor_kind=actor_kind,
            reason=reason or "条件边判定为否，引擎跳过",
            summary="ready → skipped（跳过）",
            doc_ref=task.get("doc_ref") or "",
            workflow_run_id=task.get("workflow_run_id") or "",
            trace_id=task.get("trace_id") or "",
        )

    result = {"task_id": task_id, "from_status": "ready", "status": "skipped",
              "promoted": []}
    run_id = task.get("workflow_run_id")
    if run_id:
        result["promoted"] = advance_run(data_source, run_id, actor=actor,
                                         actor_kind=actor_kind)["promoted"]
    return result


#: 补偿 mode 语义名 → 归一（历史函数名双兼容；档位语义见 E6 doc_flow_reversal）
_COMPENSATION_MODES = {
    "cancel": "cancel", "reverse": "cancel", "reverse_edge": "cancel",
    "partial": "partial", "counter": "partial", "counter_edge": "partial",
    "update": "update", "red_ink": "update", "red_ink_edge": "update",
    "compensate": "compensate", "compensate_edge": "compensate",
    "none": "none",
}
_REF_REQUIRED_MODES = ("partial", "update", "compensate")
_SYSTEM_EXECUTORS = ("system", "cron")


def _compensation_mode(bo_action: Any, params: Optional[Dict[str, Any]]) -> str:
    """从 `bo_action` 声明 / `params.mode` 归一补偿档位。"""
    declared = (params or {}).get("mode")
    if declared in (None, ""):
        if isinstance(bo_action, dict):
            declared = bo_action.get("mode") or bo_action.get("action") or "cancel"
        else:
            declared = bo_action if isinstance(bo_action, str) and bo_action.strip() else "cancel"
    mode = _COMPENSATION_MODES.get(str(declared).strip().lower())
    if mode is None:
        raise WorkflowEngineError(f"未知补偿 mode: {declared}")
    return mode


def _compensation_action(original: Dict[str, Any], mode: str,
                         params: Optional[Dict[str, Any]],
                         ref_id: Any = None) -> Optional[Dict[str, Any]]:
    """S3 接缝：把跨域补偿声明翻译成 `doc_flow.reverse` 执行配置。

    仅当原任务由 `system`/`cron` 执行（即业务动作由引擎产生）时改写
    `executor_config`；人工任务保持原执行方式。返回的 dict 同时作为补偿任务
    `inputs` 写入（`BOActionExecutor` 以 `task.inputs` 作为 Action 入参）。
    """
    if original.get("executor_type") not in _SYSTEM_EXECUTORS:
        return None
    action_params: Dict[str, Any] = dict(params or {})
    action_params["mode"] = mode
    if str(ref_id or "") != "":
        action_params.setdefault("ref_id", str(ref_id))
    outputs = original.get("outputs")
    outputs = outputs if isinstance(outputs, dict) else {}
    if action_params.get("edge_ids") in (None, "") and outputs.get("edge_ids"):
        action_params["edge_ids"] = list(outputs["edge_ids"])
    return {"action_id": "doc_flow.reverse", "params": action_params}


def compensate_task(
    data_source,
    task_id: str,
    *,
    actor: str = "",
    actor_kind: str = "system",
    reason: str = "",
    bo_action: Any = None,
    ref_id: Any = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """受控转移「补偿」：为已完成任务新建一张**补偿任务**。

    纪律:
    - 任务侧**不写对象表**（B4）：红字 / 反向一律交 BO Action（E6 三档），本函数
      只把 `bo_action` 声明写进新任务的 `meta`，**不代调**。
    - **不新增状态迁移**：原任务保持 `done`；补偿 = 「新建任务 + 业务红字」。
    - 新旧链路：`meta.compensates_task_id`（直接前驱）+
      `meta.reference_task_id`（链根，对齐 Oracle `REFERENCE_STEP_INSTANCE_ID`）。
    - 幂等**不在本层**：同一任务可多次补偿；业务幂等由 E6 红字单锚保证。
    - S3 接缝：`system`/`cron` 原任务的补偿新任务写入
      `executor_config={"action_id":"doc_flow.reverse"}` 且 `inputs=params`；
      `partial/update/compensate` 必须传 `ref_id`（否则 `REF_ID_REQUIRED`），
      `mode=none` 直接返回 `skipped` 不建单。

    Returns:
        {"task_id", "compensates_task_id", "reference_task_id",
         "workflow_run_id", "promoted": [...]}

    Raises:
        WorkflowEngineError: 任务不存在 / 原任务非 `done` / 原任务不属任何 Run /
            未知补偿 mode / 缺 ref_id
    """
    original = _task_for_recovery(data_source, task_id)
    if original is None:
        raise WorkflowEngineError(f"任务不存在: {task_id}")
    if original["status"] != "done":
        raise WorkflowEngineError(
            f"任务 {task_id} 状态为 {original['status']}，仅 done 任务可补偿"
            "（failed 未产生业务效果，无需补偿）")
    run_id = original.get("workflow_run_id") or ""
    if not run_id:
        raise WorkflowEngineError(
            f"任务 {task_id} 不属于任何 Run —— 补偿仅支持编排实例内任务")

    original_meta = original.get("meta")
    original_meta = original_meta if isinstance(original_meta, dict) else {}
    chain_root = original_meta.get("reference_task_id") or task_id
    comp_meta: Dict[str, Any] = {
        "compensates_task_id": task_id,
        "reference_task_id": chain_root,
        "reason": reason,
    }
    if bo_action is not None:
        comp_meta["bo_action"] = bo_action

    # S3 接缝：档位归一 + 业务权威锚校验 + system 任务执行配置改写
    mode = _compensation_mode(bo_action, params) if bo_action is not None else None
    if mode is not None:
        comp_meta["compensation_mode"] = mode
        if mode in _REF_REQUIRED_MODES and str(ref_id or "") == "":
            raise WorkflowEngineError(
                "REF_ID_REQUIRED: mode={0} 必须携带业务权威锚 ref_id".format(mode))
        if mode == "none":
            return {"task_id": None, "compensates_task_id": task_id,
                    "reference_task_id": chain_root, "workflow_run_id": run_id,
                    "promoted": [], "skipped": True, "mode": mode}
    action_config = (_compensation_action(original, mode, params, ref_id)
                     if mode is not None else None)
    executor_config = action_config if action_config else original.get("executor_config")
    task_inputs = action_config.get("params") if action_config else None

    new_id = uuid.uuid4().hex
    ts = now_iso()
    with data_source.transaction():
        comp_columns = _tenant_scoped_columns(
            data_source, TASK_TABLE, _TASK_COLUMNS)
        data_source.execute(
            f"INSERT INTO {TASK_TABLE} ({', '.join(comp_columns)}) "
            f"VALUES ({', '.join('?' for _ in comp_columns)})",
            _tenant_scoped_values(data_source, TASK_TABLE, (
                new_id, None, f"补偿：{original['title']}", None,
                original.get("type") or "story", "pending",
                original.get("priority") or "P2", original.get("app_id"),
                original.get("executor_type") or "human",
                original.get("executor_assignee"),
                _json_text(original.get("executor_candidates")),
                original.get("assign_policy") or "direct",
                _json_text(executor_config),
                _json_text(original.get("executor_fallback")),
                original.get("claim_timeout_seconds", 300),
                original.get("timeout_seconds"),
                _json_text(original.get("retry_policy")),
                original.get("due_at"), _json_text(original.get("sla")), None,
                run_id, original.get("workflow_node_id"), None,
                _json_text(task_inputs),
                None, None, None, None, 1, original.get("trace_id"), None,
                original.get("doc_ref"), None, actor or None, ts, None, None,
                None, _json_text(comp_meta), ts,
            )),
        )
        record_task_event(
            data_source, task_id=new_id, event_type="created",
            actor=actor, actor_kind=actor_kind or "system",
            payload={"workflow_run_id": run_id, "compensates_task_id": task_id,
                     "reference_task_id": chain_root,
                     "node_id": original.get("workflow_node_id") or ""},
            doc_ref=original.get("doc_ref") or "", workflow_run_id=run_id,
            occurred_at=ts,
        )

    advanced = advance_run(data_source, run_id, actor=actor or "engine",
                           actor_kind=actor_kind or "system")
    return {"task_id": new_id, "compensates_task_id": task_id,
            "reference_task_id": chain_root, "workflow_run_id": run_id,
            "promoted": advanced["promoted"]}
