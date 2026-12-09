# -*- coding: utf-8 -*-
"""异步补全协议 / 受控转移（跳过+补偿）/ 写权单通道守卫（async / recovery / write_guard）。

ALLOW_RAW_SQL：平台内部表（tasks / task_events）暂无 Factory；按仓库既有惯例走 raw SQL
escape hatch（同 test_decision_effect.py 注释），raw 写仅用于**预置状态**。

覆盖目标：
  A. 异步补全协议（A7）
     1. 三层归位键：批次信封 + 任务键（A6 口径）+ 可选行键
     2. 两表结构：等待单 + 回执（append-only），唯一索引去重
     3. 开单：同 attempt 唯一、期望行清单、ttl
     4. 整体补全：首条回执即 completed、重放 duplicate
     5. 部分完成（验收硬项）：逐行核销、未回行保持 waiting/partial、全到才 completed
     6. 护栏：token 不存在 / 信封不符 / 路径外行键 / 逐行单据缺行键
  B. 受控转移 C4（§12.1 C4 / §3.3 定律 1 / 综合 §5.3）
     1. 跳过: 仅 ready 合法 → 经状态机守卫 + 配对落账（TASK_EVENT + WORKLOG）
     2. 传播**复用** advance_run: when=done_or_skipped 的下游提升；
        when=done 的下游保持 pending（不写第二套级联）
     3. 非 ready / 不存在 / 重复跳过 → 确定性错误
     4. 补偿: 仅 done 任务 + 属 Run；新建补偿任务（pending → advance 提升为 ready）
     5. 新旧链路: meta.compensates_task_id（直接前驱）+ meta.reference_task_id（链根）
     6. **任务侧不写对象表**: bo_action 只作为声明落 meta，不代调
  C. 写权单通道守卫（B4，§12.1 B4 / 综合 §6.3 边界三条之二）
     1. 任务域自有表 DML 放行
     2. 业务对象表 / 边表 DML 拒绝（fail-closed）
     3. 读（SELECT）不设限
     4. 无作用域时守卫失效（非任务来源的写不归本守卫管）
     5. DML 目标识别（INSERT OR IGNORE / 引号 / 多语句）
     6. 白名单覆盖任务域表常量
"""
import json
import os
from datetime import datetime

import pytest

pytestmark = pytest.mark.unit

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.bo_action_executor import BOActionExecutor, OUTCOME_COMPLETED
from meta.core.task_async import (
    RECEIPT_TABLE,
    WAIT_STATUSES,
    WAIT_TABLE,
    AsyncWaitError,
    async_tables_exist,
    build_async_meta_objects,
    build_receipt_key,
    complete_async,
    ensure_async_tables,
    get_async_wait,
    get_receipt,
    open_async_wait,
)
from meta.core.task_event_schema import ensure_task_event_tables
from meta.core.task_idempotency import build_idem_key, ensure_idempotency_table
from meta.core.task_schema import ensure_task_tables
from meta.core.task_write_guard import (
    TASK_OWNED_TABLES,
    GuardedDataSource,
    WriteChannelViolation,
    assert_task_write_allowed,
    extract_dml_target,
    task_write_scope,
)
from meta.core.workflow_engine import (
    WorkflowEngineError,
    advance_run,
    compensate_task,
    list_run_tasks,
    skip_task,
    start_run,
)
from meta.core.workflow_store import publish_workflow

WF_KEY = "wf-c4"


def _prepare_async_guard_schema(source):
    """任务四表 + 事件账两表 + 幂等/异步表 + legacy 表（模板只建一次）。"""
    source.execute(
        "CREATE TABLE IF NOT EXISTS a7_legacy (id INTEGER PRIMARY KEY, name TEXT)"
    )
    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_idempotency_table(source)
    ensure_async_tables(source)


@pytest.fixture(scope="module")
def _async_guard_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_async_guard_tpl", _prepare_async_guard_schema)


@pytest.fixture()
def ds(tmp_path, _async_guard_db_template):
    """独立临时平台库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(
        _async_guard_db_template, tmp_path / "a7_b4.db")


def _now():
    return datetime.now().isoformat(timespec="seconds")


# ─────────────────────────────────────────────────────────────────────────────
# A. 异步补全协议（A7）
# ─────────────────────────────────────────────────────────────────────────────

def _columns(ds, table):
    return [r[1] for r in ds.execute(f"PRAGMA table_info({table})").fetchall()]


def _indexes(ds, table):
    return [r[1] for r in ds.execute(f"PRAGMA index_list({table})").fetchall()]


def _open(ds, **kw):
    params = dict(task_id="T-1", workflow_run_id="R-1", attempt=1,
                  envelope_key="ENV-1")
    params.update(kw)
    return open_async_wait(ds, **params)


# ─────────────────────────────────────────────────────────────────────────────
# 三层归位键
# ─────────────────────────────────────────────────────────────────────────────

class TestReceiptKey:
    """三层归位键 {envelope}:{run}:{task}:{attempt}[:{line}]"""

    def test_key_with_line(self):
        """TC-TAS-001: 三层齐全（信封 + 任务键 + 行键）"""
        idem = build_idem_key("R-1", "T-1", 1)
        assert build_receipt_key("ENV-1", idem, "10") == f"ENV-1:{idem}:10"

    def test_key_without_line(self):
        """TC-TAS-002: 整体补全无行键"""
        idem = build_idem_key("R-1", "T-1", 1)
        assert build_receipt_key("ENV-1", idem) == f"ENV-1:{idem}"

    def test_key_without_envelope(self):
        """TC-TAS-003: 无信封（单件回执）仅中+行两层"""
        idem = build_idem_key("", "T-1", 2)
        assert build_receipt_key("", idem, "L1") == f":{idem}:L1"

    def test_empty_idem_rejected(self):
        """TC-TAS-004: 中层任务键不得为空（必须由 A6 算法产出）"""
        with pytest.raises(AsyncWaitError):
            build_receipt_key("ENV-1", "")

    def test_separator_rejected(self):
        """TC-TAS-005: 组件含 ':' 破坏键结构 → 拒绝"""
        idem = build_idem_key("R-1", "T-1", 1)
        with pytest.raises(AsyncWaitError):
            build_receipt_key("ENV:1", idem)
        with pytest.raises(AsyncWaitError):
            build_receipt_key("ENV-1", idem, "L:1")

    def test_middle_layer_uses_a6_algorithm(self, ds):
        """TC-TAS-006: 中层键唯一口径——开单产物等于 A6 build_idem_key"""
        out = open_async_wait(ds, task_id="T-9", attempt=3)
        assert out["idem_key"] == build_idem_key(None, "T-9", 3) == "adhoc:T-9:3"


# ─────────────────────────────────────────────────────────────────────────────
# 两表
# ─────────────────────────────────────────────────────────────────────────────

class TestTables:
    """等待单 + 回执两表"""

    def test_two_objects(self):
        """TC-TAS-010: 恰两张表 task_async_waits / task_async_receipts"""
        objs = build_async_meta_objects()
        assert [o.table_name for o in objs] == [WAIT_TABLE, RECEIPT_TABLE]

    def test_wait_columns(self, ds):
        """TC-TAS-011: 等待单含三段键列 + 核销列"""
        cols = _columns(ds, WAIT_TABLE)
        for expected in ("async_token", "idem_key", "envelope_key", "task_id",
                         "workflow_run_id", "attempt", "wait_status",
                         "expected_lines", "received_lines", "outputs",
                         "created_at", "expires_at", "completed_at"):
            assert expected in cols, expected

    def test_receipt_columns(self, ds):
        """TC-TAS-012: 回执含 receipt_key / biz_line_no（append-only）"""
        cols = _columns(ds, RECEIPT_TABLE)
        for expected in ("receipt_key", "async_token", "idem_key", "envelope_key",
                         "task_id", "biz_line_no", "outputs", "occurred_at",
                         "created_at"):
            assert expected in cols, expected

    def test_unique_indexes(self, ds):
        """TC-TAS-013: token / 任务键 / 归位键三处唯一（去重靠索引）"""
        assert "uq_task_async_token" in _indexes(ds, WAIT_TABLE)
        assert "uq_task_async_idem" in _indexes(ds, WAIT_TABLE)
        assert "uq_task_async_receipt" in _indexes(ds, RECEIPT_TABLE)

    def test_ensure_idempotent_and_legacy_kept(self, ds):
        """TC-TAS-014: 重复建表无害；legacy 表不被破坏"""
        ensure_async_tables(ds)
        assert async_tables_exist(ds) == {WAIT_TABLE: True, RECEIPT_TABLE: True}
        rows = ds.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='a7_legacy'"
        ).fetchall()
        assert rows

    def test_wait_status_value_set(self):
        """TC-TAS-015: 等待单状态值域 = waiting/partial/completed（非任务状态）"""
        assert WAIT_STATUSES == ("waiting", "partial", "completed")


# ─────────────────────────────────────────────────────────────────────────────
# 开单
# ─────────────────────────────────────────────────────────────────────────────

class TestOpenWait:
    """开等待单"""

    def test_open_returns_token(self, ds):
        """TC-TAS-020: 返回 token，状态 waiting"""
        out = _open(ds)
        assert out["async_token"]
        assert out["wait_status"] == "waiting"
        assert out["idem_key"] == build_idem_key("R-1", "T-1", 1)
        assert out["envelope_key"] == "ENV-1"
        assert get_async_wait(ds, out["async_token"])["wait_status"] == "waiting"

    def test_open_with_expected_lines(self, ds):
        """TC-TAS-021: 期望行清单入单（部分完成模式）"""
        out = _open(ds, expected_line_refs=["10", "20", "30"])
        assert out["expected_lines"] == ["10", "20", "30"]
        assert get_async_wait(ds, out["async_token"])["received_lines"] == []

    def test_duplicate_open_same_attempt_rejected(self, ds):
        """TC-TAS-022: 同一任务尝试只允许一张等待单"""
        _open(ds)
        with pytest.raises(AsyncWaitError):
            _open(ds)

    def test_different_attempt_allowed(self, ds):
        """TC-TAS-023: 不同 attempt = 不同任务键 → 可各自开单（重试语义）"""
        a = _open(ds, attempt=1)
        b = _open(ds, attempt=2)
        assert a["async_token"] != b["async_token"]

    def test_empty_task_id_rejected(self, ds):
        """TC-TAS-024: task_id 必填"""
        with pytest.raises(AsyncWaitError):
            open_async_wait(ds, task_id="")

    def test_ttl_sets_expires_at(self, ds):
        """TC-TAS-025: ttl 写入 expires_at（超期由引擎判 dead）"""
        out = _open(ds, ttl_seconds=60)
        assert get_async_wait(ds, out["async_token"])["expires_at"]


# ─────────────────────────────────────────────────────────────────────────────
# 整体补全
# ─────────────────────────────────────────────────────────────────────────────

class TestCompleteSingle:
    """无期望行清单 = 整体补全"""

    def test_first_receipt_completes(self, ds):
        """TC-TAS-030: 首条回执即 completed，提示引擎迁 done"""
        token = _open(ds)["async_token"]
        out = complete_async(ds, token, {"ok": True})
        assert out["status"] == "received"
        assert out["wait_status"] == "completed"
        assert out["task_completed"] is True
        assert out["next_status"] == "done"
        assert out["missing_lines"] == []

    def test_replay_is_duplicate(self, ds):
        """TC-TAS-031: 同归位键重放 → duplicate，不重复核销"""
        token = _open(ds)["async_token"]
        complete_async(ds, token, {"n": 1})
        again = complete_async(ds, token, {"n": 1})
        assert again["status"] == "duplicate"
        assert again["wait_status"] == "completed"
        count = ds.execute(f"SELECT COUNT(*) FROM {RECEIPT_TABLE}").fetchone()[0]
        assert count == 1

    def test_unknown_token_rejected(self, ds):
        """TC-TAS-032: token 不存在 → 拒绝"""
        with pytest.raises(AsyncWaitError):
            complete_async(ds, "no-such-token")

    def test_empty_token_rejected(self, ds):
        """TC-TAS-033: 空 token → 拒绝"""
        with pytest.raises(AsyncWaitError):
            complete_async(ds, "")

    def test_envelope_mismatch_rejected(self, ds):
        """TC-TAS-034: 回执信封与开单不符 → 拒绝（fail-closed）"""
        token = _open(ds, envelope_key="ENV-1")["async_token"]
        with pytest.raises(AsyncWaitError):
            complete_async(ds, token, envelope_key="ENV-OTHER")

    def test_receipt_after_completed_rejected(self, ds):
        """TC-TAS-035: 已完成再收新回执（新键）→ 拒绝"""
        token = _open(ds)["async_token"]
        complete_async(ds, token)
        with pytest.raises(AsyncWaitError):
            complete_async(ds, token, biz_line_no="L1")


# ─────────────────────────────────────────────────────────────────────────────
# 部分完成（验收硬项）
# ─────────────────────────────────────────────────────────────────────────────

class TestCompletePartial:
    """同 attempt 下多行分别核销；未回行保持 waiting"""

    def test_line_by_line_settlement(self, ds):
        """TC-TAS-040: 逐行核销，未回行 stay waiting/partial，全到才 completed"""
        token = _open(ds, expected_line_refs=["10", "20", "30"])["async_token"]

        first = complete_async(ds, token, {"line": 10}, biz_line_no="10")
        assert first["wait_status"] == "partial"
        assert first["received_lines"] == ["10"]
        assert first["missing_lines"] == ["20", "30"]
        assert first["task_completed"] is False
        assert first["next_status"] is None

        second = complete_async(ds, token, {"line": 20}, biz_line_no="20")
        assert second["wait_status"] == "partial"
        assert second["missing_lines"] == ["30"]

        third = complete_async(ds, token, {"line": 30}, biz_line_no="30")
        assert third["wait_status"] == "completed"
        assert third["missing_lines"] == []
        assert third["task_completed"] is True

        wait = get_async_wait(ds, token)
        assert wait["received_lines"] == ["10", "20", "30"]
        assert wait["completed_at"]

    def test_unreturned_line_has_no_receipt(self, ds):
        """TC-TAS-041: 未回行不产生回执（保持等待，机器可查）"""
        token = _open(ds, expected_line_refs=["10", "20"])["async_token"]
        complete_async(ds, token, biz_line_no="10")
        rows = ds.execute(
            f"SELECT biz_line_no FROM {RECEIPT_TABLE} WHERE async_token = ?",
            (token,),
        ).fetchall()
        assert [r[0] for r in rows] == ["10"]
        assert get_async_wait(ds, token)["wait_status"] == "partial"

    def test_partial_line_replay_duplicate(self, ds):
        """TC-TAS-042: 同一行重放 → duplicate，行集合不重复累积"""
        token = _open(ds, expected_line_refs=["10", "20"])["async_token"]
        complete_async(ds, token, biz_line_no="10")
        again = complete_async(ds, token, biz_line_no="10")
        assert again["status"] == "duplicate"
        assert again["received_lines"] == ["10"]
        assert again["missing_lines"] == ["20"]

    def test_missing_line_key_rejected(self, ds):
        """TC-TAS-043: 逐行单据缺 biz_line_no → 拒绝"""
        token = _open(ds, expected_line_refs=["10"])["async_token"]
        with pytest.raises(AsyncWaitError):
            complete_async(ds, token)

    def test_unknown_line_rejected(self, ds):
        """TC-TAS-044: 路径外行键 → 拒绝"""
        token = _open(ds, expected_line_refs=["10"])["async_token"]
        with pytest.raises(AsyncWaitError):
            complete_async(ds, token, biz_line_no="99")

    def test_receipt_readable_after_completion(self, ds):
        """TC-TAS-045: 回执可按归位键读回（对账）"""
        token = _open(ds, expected_line_refs=["10"])["async_token"]
        out = complete_async(ds, token, {"x": 1}, biz_line_no="10",
                             envelope_key="ENV-1")
        rec = get_receipt(ds, out["receipt_key"])
        assert rec["biz_line_no"] == "10"
        assert rec["envelope_key"] == "ENV-1"
        assert rec["outputs"] == {"x": 1}
        assert rec["idem_key"] == build_idem_key("R-1", "T-1", 1)


# ─────────────────────────────────────────────────────────────────────────────
# B. 受控转移 C4（recovery）
# ─────────────────────────────────────────────────────────────────────────────

def _node(node_id, step, title="节点", executor="human"):
    return {"node_id": node_id, "title": title, "executor_type": executor,
            "step_number": step}


def _two_node_run(ds, edges=None):
    """发布两节点定义并实例化；advance 后 n1 为 ready、n2 待 n1。

    默认声明 n1→n2 边 —— 否则两节点都无 deps，会被 advance 一并提升。
    """
    publish_workflow(ds, workflow_key=WF_KEY, name="C4 流程",
                     nodes=[_node("n1", 1, "受理"), _node("n2", 2, "复核")],
                     edges=edges if edges is not None
                     else [{"from": "n1", "to": "n2", "when": "done"}])
    run = start_run(ds, workflow_key=WF_KEY)
    advance_run(ds, run["run_id"])
    return run


def _set_status(ds, task_id, status):
    """预置任务状态（仅测试用；平台内部表无 Factory）。"""
    with ds.transaction():
        ds.execute("UPDATE tasks SET status = ?, finished_at = ?, updated_at = ? "
                   "WHERE id = ?", (status, _now(), _now(), task_id))


def _task_row(ds, task_id):
    row = ds.execute("SELECT status, finished_at, workflow_run_id, workflow_node_id, "
                     "meta FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        return None
    return {"status": row[0], "finished_at": row[1], "workflow_run_id": row[2],
            "workflow_node_id": row[3],
            "meta": json.loads(row[4]) if row[4] else {}}


def _count(ds, sql, params=()):
    return ds.execute(sql, params).fetchone()[0]


def _insert_loose_ready_task(ds, task_id):
    """预置一张不属任何 Run 的 ready 任务（覆盖「无 Run 不传播」分支）。"""
    with ds.transaction():
        ds.execute(
            "INSERT INTO tasks (id, title, type, status, priority, executor_type, "
            "assign_policy, claim_timeout_seconds, attempt, created_at, updated_at) "
            "VALUES (?, '游离任务', 'story', 'ready', 'P2', 'human', 'direct', "
            "300, 1, ?, ?)", (task_id, _now(), _now()))


# ─────────────────────────────────────────────────────────────────────────────
# 1. 跳过
# ─────────────────────────────────────────────────────────────────────────────

class TestSkipTask:

    def test_skip_ready_task_transitions_and_records(self, ds):
        """TC-WFR-001: ready → skipped；TASK_EVENT 与 WORKLOG 配对落账"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        # advance 已为 n1 落一条 pending→ready 的 WORKLOG，故用增量断言「配对」
        worklogs_before = _count(ds, "SELECT COUNT(*) FROM task_worklogs WHERE task_id = ?",
                                 (n1,))

        result = skip_task(ds, n1, actor="alice", actor_kind="human",
                           reason="条件边判定为否")

        assert result["status"] == "skipped"
        assert result["from_status"] == "ready"
        assert _task_row(ds, n1)["status"] == "skipped"
        assert _count(ds, "SELECT COUNT(*) FROM task_events WHERE task_id = ? "
                          "AND event_type = 'status_changed' AND from_status = 'ready' "
                          "AND to_status = 'skipped'", (n1,)) == 1
        assert _count(ds, "SELECT COUNT(*) FROM task_worklogs WHERE task_id = ?",
                      (n1,)) == worklogs_before + 1

    def test_skip_marks_finished_at(self, ds):
        """TC-WFR-002: 跳过属终态 → finished_at 落值"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        skip_task(ds, n1)
        assert _task_row(ds, n1)["finished_at"]

    def test_skip_non_ready_rejected(self, ds):
        """TC-WFR-003: pending 任务（状态机无 pending→skipped）→ 报错且状态不变"""
        run = _two_node_run(ds)
        n2 = run["task_ids"]["n2"]          # n2 仍 pending（等 n1）
        with pytest.raises(WorkflowEngineError):
            skip_task(ds, n2)
        assert _task_row(ds, n2)["status"] == "pending"

    def test_skip_unknown_task_rejected(self, ds):
        """TC-WFR-004: 不存在的任务 → 报错"""
        with pytest.raises(WorkflowEngineError):
            skip_task(ds, "no-such-task")

    def test_skip_twice_rejected(self, ds):
        """TC-WFR-005: 重复跳过（终态无出边）→ 报错"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        skip_task(ds, n1)
        with pytest.raises(WorkflowEngineError):
            skip_task(ds, n1)

    def test_skip_propagates_by_when_semantics(self, ds):
        """TC-WFR-006: 传播复用 advance_run —— done_or_skipped 下游提升、done 不提升"""
        publish_workflow(ds, workflow_key=WF_KEY, name="C4 三节点",
                         nodes=[_node("n1", 1), _node("n2", 2), _node("n3", 3)],
                         edges=[{"from": "n1", "to": "n2", "when": "done_or_skipped"},
                                {"from": "n1", "to": "n3", "when": "done"}])
        run = start_run(ds, workflow_key=WF_KEY)
        advance_run(ds, run["run_id"])      # n1 → ready
        ids = run["task_ids"]

        result = skip_task(ds, ids["n1"])

        assert result["promoted"] == [ids["n2"]]
        assert _task_row(ds, ids["n2"])["status"] == "ready"
        assert _task_row(ds, ids["n3"])["status"] == "pending"

    def test_skip_task_without_run_does_not_propagate(self, ds):
        """TC-WFR-007: 无 Run 的 ready 任务可跳过，promoted 为空（不误调 advance）"""
        _insert_loose_ready_task(ds, "loose-1")
        result = skip_task(ds, "loose-1")
        assert result["status"] == "skipped"
        assert result["promoted"] == []


# ─────────────────────────────────────────────────────────────────────────────
# 2. 补偿
# ─────────────────────────────────────────────────────────────────────────────

class TestCompensateTask:

    def test_creates_linked_compensation_task(self, ds):
        """TC-WFR-020: done 任务 → 新建补偿任务，携带新旧链路"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        _set_status(ds, n1, "done")

        result = compensate_task(ds, n1, actor="bob", reason="业务变更需红字")

        new = _task_row(ds, result["task_id"])
        assert new["status"] == "ready"                 # advance 已提升
        assert new["meta"]["compensates_task_id"] == n1
        assert new["meta"]["reference_task_id"] == n1
        assert new["meta"]["reason"] == "业务变更需红字"
        assert new["workflow_run_id"] == run["run_id"]
        assert new["workflow_node_id"] == "n1"          # 同一节点（重跑该步）

    def test_new_task_title_and_attempt(self, ds):
        """TC-WFR-021: 补偿任务标题带前缀、attempt 复位为 1"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        _set_status(ds, n1, "done")
        result = compensate_task(ds, n1)
        row = ds.execute("SELECT title, attempt FROM tasks WHERE id = ?",
                         (result["task_id"],)).fetchone()
        assert row[0].startswith("补偿：")
        assert row[1] == 1

    def test_compensation_recorded_as_created_event(self, ds):
        """TC-WFR-022: 补偿任务落 created 事件（载荷含链路）"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        _set_status(ds, n1, "done")
        result = compensate_task(ds, n1)

        payload = ds.execute(
            "SELECT payload FROM task_events WHERE task_id = ? AND event_type = 'created'",
            (result["task_id"],)).fetchone()[0]
        assert json.loads(payload)["compensates_task_id"] == n1

    def test_requires_done_task(self, ds):
        """TC-WFR-023: 仅 done 可补偿（ready / failed 均拒）"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]              # ready
        with pytest.raises(WorkflowEngineError):
            compensate_task(ds, n1)
        _set_status(ds, n1, "failed")
        with pytest.raises(WorkflowEngineError):
            compensate_task(ds, n1)

    def test_requires_run_bound_task(self, ds):
        """TC-WFR-024: 不属任何 Run 的任务 → 拒绝（补偿只在编排实例内）"""
        _insert_loose_ready_task(ds, "loose-2")
        _set_status(ds, "loose-2", "done")
        with pytest.raises(WorkflowEngineError):
            compensate_task(ds, "loose-2")

    def test_chain_root_inherited_on_second_compensation(self, ds):
        """TC-WFR-025: 对补偿任务再补偿 → reference_task_id 仍指向链根"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        _set_status(ds, n1, "done")
        first = compensate_task(ds, n1)

        _set_status(ds, first["task_id"], "done")
        second = compensate_task(ds, first["task_id"])

        meta = _task_row(ds, second["task_id"])["meta"]
        assert meta["compensates_task_id"] == first["task_id"]   # 直接前驱
        assert meta["reference_task_id"] == n1                   # 链根不变

    def test_bo_action_declared_not_invoked(self, ds):
        """TC-WFR-026: bo_action 只落声明 —— 无 app 数据源也能补偿（任务不写对象表）"""
        run = _two_node_run(ds)
        n1 = run["task_ids"]["n1"]
        _set_status(ds, n1, "done")
        declaration = {"action_id": "reverse_outbound", "mode": "red_ink_edge"}
        # S3 接缝：update/red_ink 档必须携带业务权威锚 ref_id（spec §9.3.13）
        result = compensate_task(ds, n1, bo_action=declaration,
                                 ref_id="red-ink-anchor-1")
        assert _task_row(ds, result["task_id"])["meta"]["bo_action"] == declaration

    def test_compensation_visible_in_run_tasks(self, ds):
        """TC-WFR-027: 补偿任务属同一 Run（Run 任务集 +1）"""
        run = _two_node_run(ds)
        before = len(list_run_tasks(ds, run["run_id"]))
        n1 = run["task_ids"]["n1"]
        _set_status(ds, n1, "done")
        compensate_task(ds, n1)
        assert len(list_run_tasks(ds, run["run_id"])) == before + 1


# ─────────────────────────────────────────────────────────────────────────────
# C. 写权单通道守卫（B4）
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# DML 目标识别
# ─────────────────────────────────────────────────────────────────────────────

class TestExtractDmlTarget:
    """TC-B4-001~006 DML 目标识别"""

    def test_TC_B4_001_普通写法(self):
        assert extract_dml_target("INSERT INTO tasks (id) VALUES (?)") == "tasks"
        assert extract_dml_target("UPDATE tasks SET status = ? WHERE id = ?") == "tasks"
        assert extract_dml_target("DELETE FROM task_events WHERE id = ?") == "task_events"

    def test_TC_B4_002_insert_or_ignore(self):
        assert extract_dml_target("INSERT OR IGNORE INTO task_idempotency (k) VALUES (?)") \
            == "task_idempotency"
        assert extract_dml_target("INSERT OR REPLACE INTO doc_flow_edges (id) VALUES (?)") \
            == "doc_flow_edges"

    def test_TC_B4_003_引号包裹(self):
        assert extract_dml_target('UPDATE "sales_order" SET status = ?') == "sales_order"
        assert extract_dml_target("[purchase_order] 不用中括号") is None

    def test_TC_B4_004_读语句无目标(self):
        assert extract_dml_target("SELECT * FROM sales_order") is None
        assert extract_dml_target("PRAGMA foreign_keys") is None

    def test_TC_B4_005_多语句逐段检查(self):
        sql = "SELECT 1; UPDATE sales_order SET status = 'x'"
        assert extract_dml_target(sql) == "sales_order"

    def test_TC_B4_006_大小写不敏感(self):
        assert extract_dml_target("update TASKS set x = 1") == "tasks"


# ─────────────────────────────────────────────────────────────────────────────
# 白名单判定
# ─────────────────────────────────────────────────────────────────────────────

class TestAssertAllowed:
    """TC-B4-010~014 白名单判定"""

    def test_TC_B4_010_任务域表放行(self):
        for sql in (
            "INSERT INTO tasks (id) VALUES (?)",
            "UPDATE task_events SET to_status = ?",
            "INSERT OR IGNORE INTO task_idempotency (k) VALUES (?)",
            "UPDATE task_async_waits SET wait_status = 'completed'",
            "DELETE FROM task_worklogs WHERE id = ?",
        ):
            assert_task_write_allowed(sql)      # 不抛即通过

    def test_TC_B4_011_业务对象表拒绝(self):
        with pytest.raises(WriteChannelViolation):
            assert_task_write_allowed("UPDATE sales_order SET status = 'approved'")

    def test_TC_B4_012_边表拒绝(self):
        with pytest.raises(WriteChannelViolation):
            assert_task_write_allowed("INSERT INTO doc_flow_edges (id) VALUES (?)")

    def test_TC_B4_013_读不限(self):
        assert_task_write_allowed("SELECT * FROM sales_order")

    def test_TC_B4_014_违规消息含目标表(self):
        with pytest.raises(WriteChannelViolation) as ei:
            assert_task_write_allowed("UPDATE sales_order SET status = 'x'")
        assert "sales_order" in str(ei.value)


# ─────────────────────────────────────────────────────────────────────────────
# 作用域 + 代理
# ─────────────────────────────────────────────────────────────────────────────

class TestScope:
    """TC-B4-020~025 作用域与代理行为"""

    def test_TC_B4_020_作用域内任务表写放行(self, ds):
        with task_write_scope(ds) as guarded:
            guarded.execute(
                "INSERT INTO tasks (id, title, type, status, executor_type, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("T-1", "t", "automation", "ready", "system", "2026-10-04", "2026-10-04"),
            )
        assert ds.execute("SELECT COUNT(*) FROM tasks").fetchall()[0][0] == 1

    def test_TC_B4_021_作用域内业务表写拒绝(self, ds):
        with pytest.raises(WriteChannelViolation):
            with task_write_scope(ds) as guarded:
                guarded.execute("UPDATE sales_order SET status = 'x'")

    def test_TC_B4_022_读透传(self, ds):
        with task_write_scope(ds) as guarded:
            assert guarded.execute("SELECT COUNT(*) FROM tasks").fetchall()[0][0] == 0
            assert guarded.query("SELECT 1") is not None

    def test_TC_B4_023_作用域外不拦(self, ds):
        # 非任务来源（无作用域）的写不归本守卫管
        ds.execute("CREATE TABLE IF NOT EXISTS free_table (id INTEGER)")
        ds.execute("INSERT INTO free_table (id) VALUES (1)")   # 不抛
        assert ds.execute(
            "SELECT COUNT(*) FROM free_table").fetchall()[0][0] == 1

    def test_TC_B4_024_代理透传未知属性(self, ds):
        with task_write_scope(ds) as guarded:
            assert isinstance(guarded, GuardedDataSource)
            assert guarded.transaction is not None       # 透传到底层 ds

    def test_TC_B4_025_白名单覆盖任务域表常量(self):
        from meta.core import task_async, task_event_schema, task_idempotency, task_sla
        for name in (
            task_async.WAIT_TABLE, task_async.RECEIPT_TABLE,
            task_event_schema.TASK_EVENT_TABLE, task_event_schema.WORKLOG_TABLE,
            task_idempotency.TABLE, task_sla.SLA_TABLE,
        ):
            assert name in TASK_OWNED_TABLES, name


# ─────────────────────────────────────────────────────────────────────────────
# 端到端：装配进 BOActionExecutor 任务尝试
# ─────────────────────────────────────────────────────────────────────────────

def _task(ds, *, task_id="T-1", status="claimed", executor_type="system",
          action_id="demo.sync"):
    config = {"action_id": action_id}
    cols = ["id", "title", "type", "status", "executor_type", "executor_config",
            "inputs", "attempt", "workflow_run_id", "priority", "created_at", "updated_at"]
    vals = [task_id, "测试任务", "automation", status, executor_type,
            json.dumps(config), json.dumps({}), 1, "R-1", "P2", _now(), _now()]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    return task_id


def _status(ds, task_id):
    return ds.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchall()[0][0]


class TestWiredIntoExecutor:
    """TC-B4-030~032 装配后行为（含存量回归）"""

    def test_TC_B4_030_正常任务不受影响(self, ds, registry):
        _register(registry, "demo.sync", lambda p, c: {"success": True, "data": {"n": 1}})
        tid = _task(ds, action_id="demo.sync")

        outcome = BOActionExecutor(registry).start(ds, tid)

        assert outcome["status"] == OUTCOME_COMPLETED
        assert _status(ds, tid) == "done"

    def test_TC_B4_031_任务尝试内越权写被拒并回滚(self, ds, registry, monkeypatch):
        import meta.core.task_event_schema as tes

        real = tes.record_transition

        def _spy(data_source, **kwargs):
            # 模拟「任务模块绕过 BO Action 直接改业务对象表」
            data_source.execute("UPDATE sales_order SET status = 'approved' WHERE id = 1")
            return real(data_source, **kwargs)

        monkeypatch.setattr(tes, "record_transition", _spy)
        _register(registry, "demo.sync", lambda p, c: {"success": True})
        tid = _task(ds, action_id="demo.sync")

        with pytest.raises(WriteChannelViolation):
            BOActionExecutor(registry).start(ds, tid)

        # fail-closed + 回滚：任务未推进，无事件账脏数据
        assert _status(ds, tid) == "claimed"
        assert ds.execute("SELECT COUNT(*) FROM task_events").fetchall()[0][0] == 0

    def test_TC_B4_032_异步开单仍在白名单内(self, ds, registry):
        _register(registry, "demo.async", lambda p, c: {"status": "async"})
        tid = _task(ds, action_id="demo.async")

        outcome = BOActionExecutor(registry).start(ds, tid)      # 不抛即证明开单表在白名单

        assert outcome["status"] == "awaiting_async"
        assert ds.execute("SELECT COUNT(*) FROM task_async_waits").fetchall()[0][0] == 1


@pytest.fixture()
def registry():
    from meta.core.bo_action_registry import bo_action_registry

    saved = dict(bo_action_registry._actions)
    bo_action_registry.clear()
    yield bo_action_registry
    bo_action_registry._actions.clear()
    bo_action_registry._actions.update(saved)


def _register(registry, action_id, handler, **kw):
    kw.setdefault("object_type", "*")
    kw.setdefault("category", "business")
    kw.setdefault("input_schema", {"type": "object", "properties": {}})
    registry.register(action_id, handler, description="B4 测试 action", **kw)