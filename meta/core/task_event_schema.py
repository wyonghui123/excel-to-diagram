# -*- coding: utf-8 -*-
"""[A3 2026-10-02] 任务事件账 schema — TASK_EVENT + WORKLOG（append-only）

职责:
- 平台提供**唯一**的任务事件账（§12.1 A3）：TASK_EVENT（迁移事件）+ WORKLOG
  （执行记录/审计）。两者落**平台库**（§12.1 Q1 拍板，与 A1 四表同库）。
- 「每次迁移 = 一条 TASK_EVENT + 一条 WORKLOG」（§7.2 / 综合 §6.2 关系 4）
  由 `record_transition()` 一次性配对写入，不靠调用方自觉。
- 事件账 ≈ OCED event-observes-objects 底座（§16.4）：事件即携带对象关联
  （task / run / doc_ref / line_refs / agent_session_id / trace_id），
  未来导出 OCED 兼容格式即可接 PM4PY / Celonis，无需额外埋点。

纪律:
- **append-only，不可删除**（§9.7 审计完整性）：本模块只提供 INSERT 读 API，
  **不提供** update / delete；纠正靠新增事件（如 hold → release）。
- 弱引用不建 FK：task_id / workflow_run_id / event_id / doc_ref 一律无外键。
- 行级 hold 事件亦落此账（Q3 / F1：hold / release 落 TASK_EVENT，
  **不改**任何状态列）；hold 当前态由事件账派生视图聚合（归 F1）。
- 写不自提交：`data_source` 的事务由调用方（引擎）持有，配对两写在**同一事务**内。

对应方案:
  docs/superpowers/specs/2026-09-07-task-model-design.md §7.2 / §9.7 / §12.1 A3 / §16.4
  docs/superpowers/specs/2026-10-02-orchestration-task-model-state-machine-synthesis.md §6.1 / §6.2
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from meta.core.coercion import now_iso
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

# [G3 审批闭环] 审批类任务终止态 → 回写仍停在 submitted 的 change_request。
# 正常通过/驳回时 CR 已先由 BO 生效链路离开 submitted，回写为 no-op。
_APPROVAL_TASK_TERMINAL = ("cancelled", "skipped", "dead", "failed")

# [D-7 2026-11-25] 终态触发单据级后继提升（桥接任务无 workflow_run，advance_run 覆盖不到）
_SUCCESSOR_TRIGGER_STATUSES = ("done", "skipped", "cancelled", "dead")

# ─────────────────────────────────────────────────────────────────────────────
# 表名与值域常量
# ─────────────────────────────────────────────────────────────────────────────

TASK_EVENT_ID = "task_event"
TASK_EVENT_TABLE = "task_events"

WORKLOG_ID = "task_worklog"
WORKLOG_TABLE = "task_worklogs"

# 事件类型：created（进入 pending，非状态间迁移）/ status_changed（§7.2 迁移）/
# hold、release（Q3 行级阻塞事件化，不改状态列）/
# legacy_execution（Gen1 task_executions 历史行投影，账本统一 Phase 2b）/
# measurement_reversed（报工实测冲销，Spec FR-005）/
# confirm（执行确认）/ production_report（报工）/ exception_report（异常上报）/
# asset_confirm（资产任务确认）；词表与 ptom_governance.event_vocab.task_event 单源
EVENT_TYPES: Tuple[str, ...] = (
    "created", "status_changed", "hold", "release", "legacy_execution",
    "measurement_reversed", "confirm", "production_report",
    "exception_report", "asset_confirm",
)

# WORKLOG 记录类型：迁移配对 / BO 调用 / Agent 工具调用 / 长任务心跳 / 人工备注（审核意见）
WORKLOG_ENTRY_TYPES: Tuple[str, ...] = (
    "transition", "bo_call", "agent_tool", "heartbeat", "note",
)

# ─────────────────────────────────────────────────────────────────────────────
# MetaObject 兼容入口（[G7 2026-11-02] 定义唯一来源 = YAML）
#   meta/schemas/task_event.yaml  /  meta/schemas/task_worklog.yaml
# ─────────────────────────────────────────────────────────────────────────────

def get_task_event_meta_objects() -> List:
    """返回事件账两表 MetaObject（从 registry 取 YAML 定义）。"""
    from meta.core.task_schema import get_task_meta_objects

    by_id = {obj.id: obj for obj in get_task_meta_objects()}
    return [by_id[i] for i in (TASK_EVENT_ID, WORKLOG_ID) if i in by_id]


def ensure_task_event_tables(data_source):
    """在**平台库**建 task_events / task_worklogs 两表 + 索引（幂等，启动期调用）。

    定义来自 YAML，走 sync_schema_from_meta：表存在跳过、缺列补、索引
    `CREATE INDEX IF NOT EXISTS`。两表是**平台机制表**，故显式登记进表名安全白名单。

    Returns:
        本次执行的 SQL 语句列表（首次 = 2 建表 + 索引；幂等重放仅索引 IF NOT EXISTS）。
    """
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import register_table_name

    for name in (TASK_EVENT_TABLE, WORKLOG_TABLE):
        register_table_name(name)
    return sync_schema_from_meta(data_source, get_task_event_meta_objects())


def task_event_tables_exist(data_source) -> Dict[str, bool]:
    """返回 {表名: 是否存在}（验收用）。"""
    result = {}
    for name in (TASK_EVENT_TABLE, WORKLOG_TABLE):
        try:
            rows = data_source.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (name,),
            ).fetchall()
        except Exception:  # noqa: BLE001 - 库不可读视为不存在
            rows = []
        result[name] = bool(rows)
    return result


# ─────────────────────────────────────────────────────────────────────────────
# 写路径（append-only；事务由调用方持有，配对两写须在同一事务内）
# ─────────────────────────────────────────────────────────────────────────────

def _json_text(value: Any, fallback: str = "null") -> str:
    if value is None:
        return fallback
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def record_task_event(
    data_source,
    *,
    task_id: str,
    event_type: str,
    from_status: str = "",
    to_status: str = "",
    actor: str = "",
    actor_kind: str = "",
    reason: str = "",
    payload: Any = None,
    doc_ref: str = "",
    line_refs: Any = None,
    agent_session_id: str = "",
    trace_id: str = "",
    workflow_run_id: str = "",
    occurred_at: Optional[str] = None,
) -> str:
    """写一条 TASK_EVENT，返回事件 ID（不自提交）。

    适用于非状态间迁移的事件（created / hold / release）。状态间迁移请用
    `record_transition()`，以保证「一事件 + WORKLOG」配对。
    """
    if event_type not in EVENT_TYPES:
        raise ValueError(f"未知事件类型: {event_type!r}（合法值见 EVENT_TYPES）")

    event_id = uuid.uuid4().hex
    ts = occurred_at or now_iso()
    data_source.execute(
        """INSERT INTO task_events
           (id, task_id, workflow_run_id, event_type, from_status, to_status,
            actor, actor_kind, reason, payload,
            doc_ref, line_refs, agent_session_id, trace_id,
            occurred_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            event_id, task_id, workflow_run_id or None, event_type,
            from_status or None, to_status or None,
            actor or None, actor_kind or None, reason or None, _json_text(payload),
            doc_ref or None, _json_text(line_refs), agent_session_id or None,
            trace_id or None, ts, now_iso(),
        ),
    )
    return event_id


def _reproject_operations(data_source, line_refs: Any) -> None:
    """[D-6 2026-11-25] 任务迁移后重算工序状态投影（同事务、失败不阻断落账）。"""
    if not line_refs:
        return
    refs = line_refs
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except ValueError:
            return
    if not isinstance(refs, (list, tuple)):
        return
    ids = [ref for ref in refs
           if ref is not None and str(ref).strip() != '']
    if not ids:
        return
    try:
        import meta.services.status_reducers  # noqa: F401 - 触发 reducer/投影注册
        from meta.core.status_projection import apply_projection
        apply_projection(data_source, 'work_order_operation_status', ids)
    except Exception:  # noqa: BLE001 - 投影失败不回滚任务迁移（派生列可重算）
        logger.warning('[D-6] 工序状态投影失败：%s', ids, exc_info=True)


def record_transition(
    data_source,
    *,
    task_id: str,
    from_status: str,
    to_status: str,
    actor: str = "",
    actor_kind: str = "",
    reason: str = "",
    summary: str = "",
    payload: Any = None,
    detail: Any = None,
    inputs_hash: str = "",
    outputs_hash: str = "",
    doc_ref: str = "",
    line_refs: Any = None,
    workflow_run_id: str = "",
    agent_session_id: str = "",
    trace_id: str = "",
    occurred_at: Optional[str] = None,
) -> Tuple[str, str]:
    """配对写入一次状态迁移：**一条 TASK_EVENT + 一条 WORKLOG**（§7.2 契约）。

    两写在调用方事务内完成（本函数不自提交）；`worklog.event_id` 指回事件。
    迁移合法性由 A2 状态机校验——非法迁移直接抛错，账本不落脏事件
    （对齐 §12.1「边界机制必须机器化」）。

    Returns:
        (event_id, worklog_id)
    """
    from meta.core.task_state_machine import assert_transition

    assert_transition(from_status, to_status)  # 非法迁移 → TaskTransitionError

    ts = occurred_at or now_iso()
    event_id = record_task_event(
        data_source,
        task_id=task_id,
        event_type="status_changed",
        from_status=from_status,
        to_status=to_status,
        actor=actor,
        actor_kind=actor_kind,
        reason=reason,
        payload=payload,
        doc_ref=doc_ref,
        line_refs=line_refs,
        agent_session_id=agent_session_id,
        trace_id=trace_id,
        workflow_run_id=workflow_run_id,
        occurred_at=ts,
    )

    worklog_id = uuid.uuid4().hex
    data_source.execute(
        """INSERT INTO task_worklogs
           (id, task_id, workflow_run_id, event_id, entry_type,
            actor, actor_kind, summary, detail,
            inputs_hash, outputs_hash, progress_pct, doc_ref, trace_id,
            occurred_at, created_at)
           VALUES (?, ?, ?, ?, 'transition', ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)""",
        (
            worklog_id, task_id, workflow_run_id or None, event_id,
            actor or None, actor_kind or None,
            summary or f"{from_status} → {to_status}", _json_text(detail),
            inputs_hash or None, outputs_hash or None,
            doc_ref or None, trace_id or None, ts, now_iso(),
        ),
    )

    # D-6 工序状态投影：line_refs 指向工单工序时，A3 落账即重算（同事务）
    _reproject_operations(data_source, line_refs)

    # D-7 单据级推进：前序终态后，提升同单据 deps 已满足的后继（无 run 场景）
    if (str(to_status or "") in _SUCCESSOR_TRIGGER_STATUSES
            and str(doc_ref or "").startswith("work_order:")):
        try:
            from meta.core.workflow_engine import advance_doc
            advance_doc(data_source, doc_ref,
                        actor=actor or "engine",
                        actor_kind=actor_kind or "system")
        except Exception:  # noqa: BLE001 - 后继提升失败不回滚本次迁移
            logger.warning("[D-7] 单据后继提升失败：%s", doc_ref, exc_info=True)

    # [G3 审批闭环] 审批类任务终止 → 回写仍停在 submitted 的 change_request。
    # 失败只告警、不阻断任务迁移；悬挂态由 reconcile_effects 方向 4 兜底暴露。
    if to_status in _APPROVAL_TASK_TERMINAL:
        try:
            from meta.core.hook_registry import get_hook
            _cr = get_hook('change.request_service')
            _cr.on_approval_task_terminal(
                data_source, task_id, to_status, actor=actor, reason=reason,
            )
        except Exception:  # noqa: BLE001 - 回写失败不阻断任务迁移
            logger.warning(
                "审批任务终止回写 change_request 失败: task=%s to=%s",
                task_id, to_status, exc_info=True,
            )

    return event_id, worklog_id


def record_worklog(
    data_source,
    *,
    task_id: str,
    entry_type: str = "note",
    summary: str = "",
    detail: Any = None,
    actor: str = "",
    actor_kind: str = "",
    workflow_run_id: str = "",
    doc_ref: str = "",
    trace_id: str = "",
    occurred_at: Optional[str] = None,
) -> str:
    """独立写一条 WORKLOG（无状态迁移；不伪造 TASK_EVENT）。

    [M4 2026-11-15] 改派 / 加签 / SLA 改派等「非迁移」动作的审计入口。事件类型
    仍只有 5 类（`EVENT_TYPES`），扩枚举会牵动事件表 YAML 与既有断言，故不扩。
    """
    if entry_type not in WORKLOG_ENTRY_TYPES:
        raise ValueError(
            f"未知工作日志类型: {entry_type!r}（合法值见 WORKLOG_ENTRY_TYPES）")

    worklog_id = uuid.uuid4().hex
    ts = occurred_at or now_iso()
    data_source.execute(
        """INSERT INTO task_worklogs
           (id, task_id, workflow_run_id, event_id, entry_type,
            actor, actor_kind, summary, detail,
            inputs_hash, outputs_hash, progress_pct, doc_ref, trace_id,
            occurred_at, created_at)
           VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?)""",
        (
            worklog_id, task_id, workflow_run_id or None, entry_type,
            actor or None, actor_kind or None, summary or None, _json_text(detail),
            doc_ref or None, trace_id or None, ts, now_iso(),
        ),
    )
    return worklog_id


# ─────────────────────────────────────────────────────────────────────────────
# 读路径（append-only 账的查询；只 SELECT，不 UPDATE / DELETE）
# ─────────────────────────────────────────────────────────────────────────────

_EVENT_COLUMNS = (
    "id", "task_id", "event_type", "from_status", "to_status",
    "actor", "actor_kind", "reason", "payload",
    "doc_ref", "line_refs", "agent_session_id", "trace_id",
    "occurred_at", "created_at",
)

MAX_EVENTS_LIMIT = 500


def _parse_json(text: Any, fallback: Any) -> Any:
    if text is None or text == "":
        return fallback
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


def _event_row(r) -> Dict[str, Any]:
    return {
        "id": r[0], "task_id": r[1], "event_type": r[2],
        "from_status": r[3] or None, "to_status": r[4] or None,
        "actor": r[5] or None, "actor_kind": r[6] or None,
        "reason": r[7] or None, "payload": _parse_json(r[8], None),
        "doc_ref": r[9] or None, "line_refs": _parse_json(r[10], None),
        "agent_session_id": r[11] or None, "trace_id": r[12] or None,
        "occurred_at": r[13] or None, "created_at": r[14] or None,
    }


def list_task_events(data_source, task_id: str, *,
                     limit: int = 200) -> List[Dict[str, Any]]:
    """取一个任务的事件时间轴（升序：最早 → 最新）。

    只读（append-only 账，无 update / delete）；limit 截取**最早段**（配合前端
    「加载更早」语义；当前 P1 一次拉全，量级小）。

    Raises:
        ValueError: task_id 为空 / limit 非正。
    """
    if not task_id:
        raise ValueError("task_id 不能为空")
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError(f"limit 非法：{limit!r}")
    if limit <= 0:
        raise ValueError(f"limit 必须为正：{limit}")
    limit = min(limit, MAX_EVENTS_LIMIT)

    rows = data_source.execute(
        f"SELECT {', '.join(_EVENT_COLUMNS)} FROM {TASK_EVENT_TABLE} "
        f"WHERE task_id = ? ORDER BY occurred_at ASC, created_at ASC LIMIT ?",
        (str(task_id), limit),
    ).fetchall()
    return [_event_row(r) for r in rows]


# ─────────────────────────────────────────────────────────────────────────────
# WORKLOG 只读消费（附录 C 选项 A 承诺的审计/执行记录查询入口）
# ─────────────────────────────────────────────────────────────────────────────

_WORKLOG_COLUMNS = (
    "id", "task_id", "workflow_run_id", "event_id", "entry_type",
    "actor", "actor_kind", "summary", "detail",
    "inputs_hash", "outputs_hash", "progress_pct", "doc_ref", "trace_id",
    "occurred_at", "created_at",
)

MAX_WORKLOGS_LIMIT = 500


def _worklog_row(r) -> Dict[str, Any]:
    return {
        "id": r[0], "task_id": r[1], "workflow_run_id": r[2] or None,
        "event_id": r[3] or None, "entry_type": r[4],
        "actor": r[5] or None, "actor_kind": r[6] or None,
        "summary": r[7] or None, "detail": _parse_json(r[8], None),
        "inputs_hash": r[9] or None, "outputs_hash": r[10] or None,
        "progress_pct": r[11], "doc_ref": r[12] or None,
        "trace_id": r[13] or None,
        "occurred_at": r[14] or None, "created_at": r[15] or None,
    }


def list_task_worklogs(data_source, task_id: str, *,
                       limit: int = 200) -> List[Dict[str, Any]]:
    """取一个任务的 WORKLOG 执行记录（升序）。

    只读（append-only 账）；迁移配对 / bo_call / agent_tool / heartbeat / note
    全部返回，`detail` JSON 已解析。供任务详情 / 审计查询消费（附录 C 选项 A）。

    Raises:
        ValueError: task_id 为空 / limit 非正。
    """
    if not task_id:
        raise ValueError("task_id 不能为空")
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError(f"limit 非法：{limit!r}")
    if limit <= 0:
        raise ValueError(f"limit 必须为正：{limit}")
    limit = min(limit, MAX_WORKLOGS_LIMIT)

    # limit 已校验为 int 并 clamp：内联为字面量，避免 tail 占位符与
    # apply_tenant_scope 追加的 tenant_id 参数顺序错位
    sql, params = apply_tenant_scope(
        f"SELECT {', '.join(_WORKLOG_COLUMNS)} FROM {WORKLOG_TABLE} "
        f"WHERE task_id = ? ORDER BY occurred_at ASC, created_at ASC "
        f"LIMIT {int(limit)}",
        (str(task_id),),
        table=WORKLOG_TABLE, data_source=data_source)
    rows = data_source.execute(sql, params).fetchall()
    return [_worklog_row(r) for r in rows]


def task_duration_from_worklogs(data_source, task_id: str) -> Dict[str, Any]:
    """按 WORKLOG 账派生任务执行时长（claim→done；idx_task_worklogs_task 注释口径）。

    Returns:
        ``{"first_at": ..., "last_at": ..., "count": N, "duration_sec": ...}``；
        无记录时 count=0、其余为 None。纯只读派生，无副作用。
    """
    sql, params = apply_tenant_scope(
        f"SELECT MIN(occurred_at), MAX(occurred_at), COUNT(1) "
        f"FROM {WORKLOG_TABLE} WHERE task_id = ?",
        (str(task_id),),
        table=WORKLOG_TABLE, data_source=data_source)
    rows = data_source.execute(sql, params).fetchone()
    if not rows or not rows[2]:
        return {"first_at": None, "last_at": None, "count": 0,
                "duration_sec": None}
    first_at, last_at, count = rows[0], rows[1], int(rows[2])
    duration_sec: Optional[float] = None
    if first_at and last_at:
        fmts = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")
        try:
            def _parse(ts: str):
                ts = str(ts).strip()
                for f in fmts:
                    try:
                        return datetime.strptime(ts[:26 if f.endswith('%f') else 19], f)
                    except ValueError:
                        continue
                raise ValueError(ts)
            delta = _parse(last_at) - _parse(first_at)
            duration_sec = round(delta.total_seconds(), 3)
        except ValueError:
            duration_sec = None
    return {"first_at": first_at, "last_at": last_at, "count": count,
            "duration_sec": duration_sec}