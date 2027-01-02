# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：任务 SLA/挂起测试自建 SQLite 平台表，PG 下模块级 skip
# ALLOW_RAW_SQL: 批228 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""任务 SLA 与挂起：hold/release 事件化 + SLA 独立第二轴 + 超时改派（F1/F2/M4-4）。

合并自 test_task_hold / test_task_sla / test_task_sla_reassign。
三者均为 unit 标记，ds fixture 取并集共用；_count / _task_row 等重名 helper
按来源前缀改名（_hold_count / _sla_count / _sla_task_row / _reassign_task_row）。

ALLOW_RAW_SQL: 测试替身直接建 tasks / task_events / task_slas 等平台内部表并写
raw SQL 预置脏数据；仅豁免本文件。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import pytest  # noqa: E402
from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: 任务 SLA/挂起测试自建 SQLite 平台表，PG 下模块级 skip'),
]

from meta.core.task_event_schema import (  # noqa: E402
    TASK_EVENT_TABLE,
    WORKLOG_TABLE,
    ensure_task_event_tables,
)
from meta.core.task_hold import (  # noqa: E402
    HOLD_VIEW,
    TaskHoldError,
    current_holds,
    ensure_hold_view,
    hold_findings,
    hold_task,
    hold_view_exists,
    rebuild_hold_view,
    release_task,
)
from meta.core.task_sla import (  # noqa: E402
    ACTIVE_STAGES,
    ON_BREACH_ACTIONS,
    SLA_STAGES,
    SlaError,
    cancel_sla,
    close_sla,
    ensure_sla_tables,
    evaluate_sla,
    get_sla,
    list_slas,
    open_sla,
    open_sla_for_task,
    pause_sla,
    resume_sla,
    sla_tables_exist,
)
from meta.core.task_schema import ensure_task_tables  # noqa: E402
from meta.core.workflow_engine import (  # noqa: E402
    advance_run,
    list_run_tasks,
    start_run,
)
from meta.core.workflow_store import publish_workflow  # noqa: E402
from meta.tools.task_hold_reconcile import main as hold_reconcile_main  # noqa: E402

WF_KEY = "wf-f1"
AT = "2026-10-03T10:00:00"

T0 = datetime(2026, 10, 2, 9, 0, 0)
NOW = datetime(2026, 11, 15, 10, 0, 0)


# ─────────────────────────────────────────────────────────────────────────────
# 共用夹具
# ─────────────────────────────────────────────────────────────────────────────

def _prepare_sla_hold_schema(source):
    """任务四表 + 事件账 + hold 视图 + SLA/参与/委派/幂等表（模板只建一次）。"""
    from meta.core.task_delegation import ensure_delegation_tables
    from meta.core.task_idempotency import ensure_idempotency_table
    from meta.core.task_participation import ensure_participation_tables

    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_hold_view(source)
    ensure_idempotency_table(source)
    ensure_participation_tables(source)
    ensure_delegation_tables(source)
    ensure_sla_tables(source)


@pytest.fixture(scope="module")
def _sla_hold_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_sla_hold_tpl", _prepare_sla_hold_schema)


@pytest.fixture()
def ds(tmp_path, _sla_hold_db_template):
    """独立临时平台库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(
        _sla_hold_db_template, tmp_path / "task_sla_hold.db")


# ===========================================================================
# 一、hold / release 事件化 + 当前态派生视图（原 test_task_hold.py）
#
# 测试 meta.core.task_hold 的 hold_task / release_task / current_holds /
# ensure_hold_view / rebuild_hold_view / hold_findings
#
# 覆盖目标（对齐 §12 F1 / §12.1 Q3 / 综合 §6.3）:
#   1. **不改状态列**: hold / release 前后 tasks 行逐字段不变（护住纪律核心回归）
#   2. 事件化: hold / release 各落一条 TASK_EVENT；不产生 status_changed / WORKLOG
#   3. 严格交替: 重复 hold 同码 / 释放未激活 / 空 hold_code / 任务不存在 → 确定性错误
#   4. 派生态: active_flag 差值语义、多码并存互不干扰、release 后可再 hold
#   5. 视图: ensure 幂等、rebuild 原子替换 + 修复漂移、视图缺失读取报错
#   6. 巡检: 干净态 ok；账缺失 / 视图缺失 / 未交替 / 缺 hold_code 均被机器发现
#   7. CLI: --json 机读 / --strict 退出码 / --rebuild 端到端 / 缺库 exit 2
# ===========================================================================

def _single_task(ds, key=WF_KEY):
    """发布单节点定义并实例化；advance 后该节点为 ready。"""
    publish_workflow(ds, workflow_key=key, name="F1 流程",
                     nodes=[{"node_id": "n1", "title": "受理",
                             "executor_type": "human", "step_number": 1}],
                     edges=None)
    run = start_run(ds, workflow_key=key)
    advance_run(ds, run["run_id"])
    tasks = list_run_tasks(ds, run["run_id"])
    return run, tasks[0]


def _task_snapshot(ds, task_id):
    """任务整行快照（逐字段比对，锁死「不改状态列」）。"""
    return ds.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()


def _hold_count(ds, sql, params=()):
    return ds.execute(sql, params).fetchone()[0]


def _raw_event(ds, task_id, event_type, payload, occurred_at=AT):
    """绕过入口 API 直插事件（预置脏数据用）。"""
    with ds.transaction():
        ds.execute(
            "INSERT INTO {0} (id, task_id, event_type, payload, occurred_at, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)".format(TASK_EVENT_TABLE),
            (uuid.uuid4().hex, task_id, event_type, payload, occurred_at, occurred_at),
        )


class TestHoldAndRelease:
    def test_hold_writes_event_only_row_unchanged(self, ds):
        """TC-WFH-001: hold 只落一条事件，tasks 整行（含 status）逐字段不变。"""
        _, task = _single_task(ds)
        before = _task_snapshot(ds, task["id"])

        event_id = hold_task(
            ds, task["id"], hold_code="Q1", reason="质量待判",
            actor="u-1", actor_kind="human", doc_ref="SO-1", occurred_at=AT)

        assert _task_snapshot(ds, task["id"]) == before          # 整行不变
        rows = ds.execute(
            "SELECT id, event_type, from_status, to_status, actor, actor_kind, "
            "reason, payload, doc_ref, occurred_at FROM {0} WHERE id = ?".format(
                TASK_EVENT_TABLE), (event_id,)).fetchall()
        assert len(rows) == 1
        eid, etype, from_s, to_s, actor, akind, reason, payload, doc_ref, occ = rows[0]
        assert (eid, etype) == (event_id, "hold")
        assert from_s is None and to_s is None                    # 非迁移事件
        assert (actor, akind) == ("u-1", "human")
        assert reason == "质量待判"
        assert json.loads(payload)["hold_code"] == "Q1"
        assert doc_ref == "SO-1"
        assert occ == AT

    def test_hold_records_no_status_event_or_worklog(self, ds):
        """TC-WFH-002: hold 不新增 status_changed，也不写 WORKLOG。"""
        _, task = _single_task(ds)
        events_before = _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(TASK_EVENT_TABLE))
        logs_before = _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(WORKLOG_TABLE))
        transitions_before = _hold_count(
            ds, "SELECT COUNT(*) FROM {0} WHERE event_type = 'status_changed'".format(
                TASK_EVENT_TABLE))

        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        assert _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(TASK_EVENT_TABLE)) \
            == events_before + 1
        assert _hold_count(
            ds,
            "SELECT COUNT(*) FROM {0} WHERE event_type = 'status_changed'".format(
                TASK_EVENT_TABLE)) == transitions_before
        assert _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(WORKLOG_TABLE)) \
            == logs_before

    def test_duplicate_hold_rejected(self, ds):
        """TC-WFH-003: 同 (task, hold_code) 未释放前重复 hold 被拒绝。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        with pytest.raises(TaskHoldError):
            hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        assert _hold_count(
            ds, "SELECT COUNT(*) FROM {0} WHERE event_type = 'hold'".format(
                TASK_EVENT_TABLE)) == 1

    def test_release_requires_active_hold(self, ds):
        """TC-WFH-004: 未 hold 直接 release 被拒绝，账本不落脏事件。"""
        _, task = _single_task(ds)
        before = _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(TASK_EVENT_TABLE))
        with pytest.raises(TaskHoldError):
            release_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        assert _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(TASK_EVENT_TABLE)) == before

    def test_release_clears_active_flag(self, ds):
        """TC-WFH-005: release 后派生态回落到 0；任务行仍不变。"""
        _, task = _single_task(ds)
        before = _task_snapshot(ds, task["id"])
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        release_task(ds, task["id"], hold_code="Q1", reason="质量通过",
                     actor="u-2", actor_kind="human", occurred_at="2026-10-03T11:00:00")

        assert _task_snapshot(ds, task["id"]) == before
        row = [r for r in current_holds(ds, active_only=False)
               if r["task_id"] == task["id"]][0]
        assert row["active_flag"] == 0
        assert row["event_count"] == 2
        assert current_holds(ds) == []                    # active_only 默认

    def test_hold_code_required(self, ds):
        """TC-WFH-006: hold_code 为空 → hold / release 均拒绝。"""
        _, task = _single_task(ds)
        with pytest.raises(TaskHoldError):
            hold_task(ds, task["id"], hold_code="  ", occurred_at=AT)
        with pytest.raises(TaskHoldError):
            release_task(ds, task["id"], hold_code="", occurred_at=AT)

    def test_unknown_task_rejected(self, ds):
        """TC-WFH-007: 任务不存在 → 拒绝，事件账不落脏。"""
        before = _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(TASK_EVENT_TABLE))
        with pytest.raises(TaskHoldError):
            hold_task(ds, "no-such-task", hold_code="Q1", occurred_at=AT)
        with pytest.raises(TaskHoldError):
            release_task(ds, "no-such-task", hold_code="Q1", occurred_at=AT)
        assert _hold_count(ds, "SELECT COUNT(*) FROM {0}".format(TASK_EVENT_TABLE)) == before

    def test_multiple_codes_independent(self, ds):
        """TC-WFH-008: 同任务多 hold 码并存，释放其一不影响另一。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        hold_task(ds, task["id"], hold_code="CREDIT", occurred_at=AT)

        active = {r["hold_code"]: r["active_flag"] for r in current_holds(ds)}
        assert active == {"Q1": 1, "CREDIT": 1}

        release_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        active = {r["hold_code"]: r["active_flag"]
                  for r in current_holds(ds, active_only=False)}
        assert active == {"Q1": 0, "CREDIT": 1}

    def test_release_then_hold_again_allowed(self, ds):
        """TC-WFH-009: release 后同码可再次 hold（严格交替，账本累积）。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        release_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        row = current_holds(ds)[0]
        assert row["hold_code"] == "Q1"
        assert row["active_flag"] == 1
        assert row["event_count"] == 3


class TestCurrentHolds:
    def test_view_derives_active_flag(self, ds):
        """TC-WFH-020: 视图按 (task, hold_code) 差值派生当前态。"""
        _, task = _single_task(ds)
        assert hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        rows = current_holds(ds, task_id=task["id"])
        assert len(rows) == 1
        r = rows[0]
        assert r["hold_code"] == "Q1"
        assert r["active_flag"] == 1
        assert r["event_count"] == 1
        assert r["first_hold_at"] == AT
        assert r["last_event_at"] == AT

    def test_active_only_filter(self, ds):
        """TC-WFH-021: active_only 过滤已释放的 hold 组。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        hold_task(ds, task["id"], hold_code="Q2", occurred_at=AT)
        release_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        assert [r["hold_code"] for r in current_holds(ds)] == ["Q2"]
        assert [r["hold_code"] for r in current_holds(ds, active_only=False)] \
            == ["Q1", "Q2"]

    def test_filter_by_task_and_run(self, ds):
        """TC-WFH-022: 可按 task_id / run_id 过滤。"""
        run, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        assert len(current_holds(ds, task_id=task["id"])) == 1
        assert len(current_holds(ds, run_id=run["run_id"])) == 1
        assert current_holds(ds, task_id="no-such-task") == []
        assert current_holds(ds, run_id="no-such-run") == []

    def test_view_missing_raises(self, ds):
        """TC-WFH-023: 派生视图缺失时读取 fail-loud（不直查事件明细）。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        with ds.transaction():
            ds.execute("DROP VIEW IF EXISTS {0}".format(HOLD_VIEW))

        with pytest.raises(TaskHoldError):
            current_holds(ds)

    def test_ensure_view_idempotent(self, ds):
        """TC-WFH-024: ensure 幂等（已存在返回 False，不覆盖）。"""
        assert hold_view_exists(ds)
        assert ensure_hold_view(ds) is False

    def test_rebuild_restores_drift(self, ds):
        """TC-WFH-025: 视图被篡改 → 巡检发现漂移 → rebuild 修复。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        with ds.transaction():
            ds.execute("DROP VIEW IF EXISTS {0}".format(HOLD_VIEW))
            ds.execute("CREATE VIEW {0} AS SELECT 1 AS task_id".format(HOLD_VIEW))

        report = hold_findings(ds)
        assert "HOLD_VIEW_SQL_DRIFT" in report.codes()

        rebuilt = rebuild_hold_view(ds)
        assert rebuilt.ok and rebuilt.view_rebuilt and rebuilt.view_existed
        assert rebuilt.error == ""
        assert "HOLD_VIEW_SQL_DRIFT" not in hold_findings(ds).codes()
        assert current_holds(ds)[0]["active_flag"] == 1

    def test_rebuild_when_view_missing(self, ds):
        """TC-WFH-026: 视图缺失时 rebuild 直接建出（view_existed=False）。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        with ds.transaction():
            ds.execute("DROP VIEW IF EXISTS {0}".format(HOLD_VIEW))

        rebuilt = rebuild_hold_view(ds)
        assert rebuilt.ok and rebuilt.view_rebuilt and not rebuilt.view_existed
        assert current_holds(ds)[0]["hold_code"] == "Q1"


class TestHoldFindings:
    def test_clean_state_ok(self, ds):
        """TC-WFH-040: 正常交替 → 巡检 ok，无 findings。"""
        _, task = _single_task(ds)
        hold_task(ds, task["id"], hold_code="Q1", occurred_at=AT)
        hold_task(ds, task["id"], hold_code="Q2", occurred_at=AT)
        release_task(ds, task["id"], hold_code="Q1", occurred_at=AT)

        report = hold_findings(ds)
        assert report.ok and report.findings == []
        assert report.hold_event_count == 3
        assert report.active_hold_count == 1

    def test_event_table_missing(self, tmp_path):
        """TC-WFH-041: 事件账不存在 → fail-loud 早返回。"""
        from meta.core.datasource import get_data_source

        source = get_data_source("sqlite", database=str(tmp_path / "empty.db"))
        report = hold_findings(source)
        assert not report.ok
        assert report.codes() == ["HOLD_EVENT_TABLE_MISSING"]

    def test_view_missing_flagged(self, ds):
        """TC-WFH-042: 视图缺失 → HOLD_VIEW_MISSING。"""
        with ds.transaction():
            ds.execute("DROP VIEW IF EXISTS {0}".format(HOLD_VIEW))
        report = hold_findings(ds)
        assert "HOLD_VIEW_MISSING" in report.codes()

    def test_alternation_violation_flagged(self, ds):
        """TC-WFH-043: 绕过入口直写两条 hold → 差值=2 → HOLD_STATE_INCONSISTENT。"""
        _, task = _single_task(ds)
        _raw_event(ds, task["id"], "hold", json.dumps({"hold_code": "Q1"}))
        _raw_event(ds, task["id"], "hold", json.dumps({"hold_code": "Q1"}))

        report = hold_findings(ds)
        assert not report.ok
        assert "HOLD_STATE_INCONSISTENT" in report.codes()
        assert report.active_hold_count == 0     # 差值 2 不算激活

    def test_event_without_code_flagged(self, ds):
        """TC-WFH-044: hold 事件缺 hold_code → HOLD_EVENT_WITHOUT_CODE。"""
        _, task = _single_task(ds)
        _raw_event(ds, task["id"], "hold", None)

        report = hold_findings(ds)
        assert not report.ok
        assert "HOLD_EVENT_WITHOUT_CODE" in report.codes()

    def test_non_hold_events_not_counted(self, ds):
        """TC-WFH-045: created / status_changed 不计入 hold 事件数。"""
        _, task = _single_task(ds)
        report = hold_findings(ds)
        assert report.hold_event_count == 0
        assert report.ok


@pytest.fixture()
def db_file(tmp_path):
    """落盘平台库（CLI 需要真实文件路径）。"""
    from meta.core.datasource import get_data_source

    path = str(tmp_path / "cli.db")
    source = get_data_source("sqlite", database=path)
    with source.transaction():
        ensure_task_tables(source)
        ensure_task_event_tables(source)
        ensure_hold_view(source)
    return path


class TestCli:
    def test_cli_json_clean(self, db_file, capsys):
        """TC-WFH-050: --json 机读输出（无 rebuild 时该字段为 null）。"""
        from meta.core.datasource import get_data_source

        ds = get_data_source("sqlite", database=db_file)
        _raw_event(ds, "t-1", "hold", json.dumps({"hold_code": "Q1"}))
        _raw_event(ds, "t-1", "release", json.dumps({"hold_code": "Q1"}))

        code = hold_reconcile_main(["--db", db_file, "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == 0
        assert payload["report"]["ok"] is True
        assert payload["report"]["hold_event_count"] == 2
        assert payload["report"]["active_hold_count"] == 0
        assert payload["rebuild"] is None

    def test_cli_strict_exit_code(self, db_file):
        """TC-WFH-051: --strict 仅在 error 级 findings 时退出码 1。"""
        from meta.core.datasource import get_data_source

        ds = get_data_source("sqlite", database=db_file)
        with ds.transaction():
            ds.execute("DROP VIEW IF EXISTS {0}".format(HOLD_VIEW))

        assert hold_reconcile_main(["--db", db_file]) == 0            # 非 strict
        assert hold_reconcile_main(["--db", db_file, "--strict"]) == 1

    def test_cli_rebuild_restores_view(self, db_file, capsys):
        """TC-WFH-052: --rebuild 重建视图并复检（端到端）。"""
        from meta.core.datasource import get_data_source

        ds = get_data_source("sqlite", database=db_file)
        with ds.transaction():
            ds.execute("DROP VIEW IF EXISTS {0}".format(HOLD_VIEW))

        assert hold_reconcile_main(["--db", db_file, "--rebuild"]) == 0
        assert hold_view_exists(ds)
        assert "视图重建: OK" in capsys.readouterr().out

    def test_cli_missing_db_exit_2(self, tmp_path):
        """TC-WFH-053: --db 指向不存在文件 → exit 2（不静默新建空库）。"""
        assert hold_reconcile_main(
            ["--db", str(tmp_path / "nope.db")]) == 2


# ===========================================================================
# 二、SLA 独立对象（原 test_task_sla.py）
#
# 测试 meta.core.task_sla（第二轴：Stage × Has breached）
#
# 覆盖目标（对齐 §12.1 F2 / 综合 §4.2-3 / §12.1 Q3）：
#   1. 独立第二轴：Stage（in_progress/paused/completed/cancelled）+ has_breached 正交
#   2. 业务时间口径：暂停累计扣除；结束态按 ended_at 冻结
#   3. 阈值快照：warn_at_pct / alert_at_pct / grace_seconds / on_breach
#   4. 不污染主状态：SLA 生命周期不写 Task 状态列、不入事件账
# ===========================================================================

def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _sla_task_row(ds, task_id="T-1", *, sla=None, due_at=None):
    now = T0.isoformat(timespec="seconds")
    cols = ["id", "title", "type", "status", "executor_type", "sla", "due_at",
            "priority", "created_at", "updated_at"]
    vals = [task_id, "任务", "story", "in_progress", "human",
            json.dumps(sla) if sla is not None else None,
            due_at.isoformat(timespec="seconds") if due_at else None,
            "P2", now, now]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    return task_id


def _sla_count(ds, table, where="1=1", params=()):
    return ds.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchall()[0][0]


class TestSchema:
    """TC-F2-001~002 建表"""

    def test_TC_F2_001_建表(self, ds):
        assert sla_tables_exist(ds) == {"task_slas": True}
        assert SLA_STAGES == ("in_progress", "paused", "completed", "cancelled")
        assert ACTIVE_STAGES == ("in_progress", "paused")

    def test_TC_F2_002_建表幂等(self, ds):
        ensure_sla_tables(ds)          # 重放不报错
        ensure_sla_tables(ds)
        assert sla_tables_exist(ds)["task_slas"] is True


class TestOpen:
    """TC-F2-010~012 开单与任务桥接"""

    def test_TC_F2_010_开单派生due(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0,
                       on_breach="reassign")

        assert sla["stage"] == "in_progress"
        assert sla["has_breached"] == 0
        assert sla["last_escalation_rung"] == 0
        assert sla["on_breach"] == "reassign"
        assert sla["start_at"] == T0.isoformat(timespec="seconds")
        assert sla["due_at"] == _at(60).isoformat(timespec="seconds")

    def test_TC_F2_011_按任务快照开单(self, ds):
        _sla_task_row(ds, sla={"warn_at_pct": 70, "grace_seconds": 300,
                               "on_breach": "escalate_fallback"},
                      due_at=_at(120))
        sla = open_sla_for_task(ds, "T-1", start_at=T0)

        assert sla["warn_at_pct"] == 70
        assert sla["grace_seconds"] == 300
        assert sla["on_breach"] == "escalate_fallback"
        assert sla["target_seconds"] == 7200        # 由 due_at 反推
        assert sla["workflow_run_id"] is None

    def test_TC_F2_012_任务不存在(self, ds):
        with pytest.raises(SlaError):
            open_sla_for_task(ds, "T-nope")


class TestProgress:
    """TC-F2-020~026 evaluate_sla"""

    def test_TC_F2_020_初始无告警(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        p = evaluate_sla(sla, now=T0)

        assert p["pct_used"] == 0.0
        assert p["is_warn"] is False and p["is_breached"] is False

    def test_TC_F2_021_到预警阈值(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, warn_at_pct=80,
                       start_at=T0)
        p = evaluate_sla(sla, now=_at(49))          # 49min / 60min ≈ 81.7%

        assert p["is_warn"] is True
        assert p["is_breached"] is False

    def test_TC_F2_022_越线(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        p = evaluate_sla(sla, now=_at(61))

        assert p["is_breached"] is True
        assert p["is_dead_letter"] is False

    def test_TC_F2_023_宽限期后死信(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, grace_seconds=600,
                       start_at=T0)

        assert evaluate_sla(sla, now=_at(65))["is_dead_letter"] is False
        assert evaluate_sla(sla, now=_at(71))["is_dead_letter"] is True

    def test_TC_F2_024_暂停扣除业务时间(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        pause_sla(ds, sla["id"], at=_at(30))

        p = evaluate_sla(get_sla(ds, sla["id"]), now=_at(50))

        # 暂停期间业务时间冻结在 30min
        assert p["elapsed_seconds"] == pytest.approx(1800, abs=1)

    def test_TC_F2_025_恢复后继续计时(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        pause_sla(ds, sla["id"], at=_at(30))
        resumed = resume_sla(ds, sla["id"], at=_at(50))

        assert resumed["stage"] == "in_progress"
        assert resumed["paused_seconds"] == pytest.approx(1200, abs=1)
        p = evaluate_sla(resumed, now=_at(70))
        assert p["elapsed_seconds"] == pytest.approx(3000, abs=1)   # 70 - 20(暂停)

    def test_TC_F2_026_结束态冻结(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        closed = close_sla(ds, sla["id"], achieved=True, at=_at(30))

        p = evaluate_sla(closed, now=_at(999))
        assert p["pct_used"] == pytest.approx(50.0, abs=0.1)
        assert p["is_breached"] is False


class TestLifecycle:
    """TC-F2-030~033 pause/resume/close/cancel"""

    def test_TC_F2_030_暂停态校验(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        pause_sla(ds, sla["id"], at=_at(10))

        with pytest.raises(SlaError):
            pause_sla(ds, sla["id"], at=_at(20))      # 已 paused，不能重复暂停
        with pytest.raises(SlaError):
            resume_sla(ds, open_sla(ds, task_id="T-2", target_seconds=60,
                                    start_at=T0)["id"], at=_at(20))  # 未暂停不能恢复

    def test_TC_F2_031_关闭记越线(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        closed = close_sla(ds, sla["id"], achieved=False, at=_at(30))

        assert closed["stage"] == "completed"
        assert closed["has_breached"] == 1
        assert closed["ended_at"] is not None

    def test_TC_F2_032_作废不计越线(self, ds):
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        cancelled = cancel_sla(ds, sla["id"], at=_at(120))

        assert cancelled["stage"] == "cancelled"
        assert cancelled["has_breached"] == 0

    def test_TC_F2_033_按任务与活跃过滤(self, ds):
        a = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        open_sla(ds, task_id="T-2", target_seconds=3600, start_at=T0)
        close_sla(ds, a["id"], achieved=True, at=_at(10))

        assert len(list_slas(ds, task_id="T-1")) == 1
        assert len(list_slas(ds, task_id="T-1", active_only=True)) == 0
        assert len(list_slas(ds, active_only=True)) == 1


class TestSecondAxis:
    """TC-F2-040~041 双轴 ≠ 双状态列"""

    def test_TC_F2_040_不写任务状态不落事件账(self, ds):
        _sla_task_row(ds, "T-1")
        sla = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        pause_sla(ds, sla["id"], at=_at(10))
        resume_sla(ds, sla["id"], at=_at(20))
        close_sla(ds, sla["id"], achieved=False, at=_at(4000))

        # 任务状态列与事件账完全未被 SLA 生命周期触碰（Q3 拍板）
        assert ds.execute("SELECT status FROM tasks WHERE id='T-1'").fetchall()[0][0] == "in_progress"
        assert _sla_count(ds, "task_events") == 0

    def test_TC_F2_041_两轴正交(self, ds):
        """stage 与 has_breached 是两条独立轴：未越线也可关闭，越线也可仍在计时。"""
        a = open_sla(ds, task_id="T-1", target_seconds=3600, start_at=T0)
        b = open_sla(ds, task_id="T-2", target_seconds=60, start_at=T0)
        closed = close_sla(ds, a["id"], achieved=True, at=_at(10))

        assert closed["stage"] == "completed" and closed["has_breached"] == 0
        still = get_sla(ds, b["id"])
        assert still["stage"] == "in_progress"
        assert evaluate_sla(still, now=_at(30))["is_breached"] is True
        assert ON_BREACH_ACTIONS == ("notify", "reassign", "escalate_fallback", "dead_letter")


# ===========================================================================
# 三、SLA 开单 + 超时改派（原 test_task_sla_reassign.py）
#
# 覆盖:
#   1. 开单派生：首步 sla_hours → {target_seconds, warn/alert, grace, on_breach} + due_at
#   2. 开单落库：sla 单存在且目标与任务快照一致；无 sla_hours 不动
#   3. 未越线不改派（告警不是触发）
#   4. 越线（T2）改派一次 + worklog action=sla_reassign + 幂等（同轮重放不重复）
#   5. 默认关闭：无 executor_config.sla_on_breach 不改派
#   6. 兜底人缺失 / action≠reassign 不改派
#   7. 非审批任务同样生效
#   8. 终态任务不改派（错误收集，不中断整轮）
# ===========================================================================

_COLS = ["id", "title", "type", "status", "priority", "app_id",
         "executor_type", "assign_policy", "executor_assignee",
         "executor_candidates", "executor_config", "inputs", "attempt",
         "workflow_run_id", "doc_ref", "doc_ref_type", "created_by",
         "created_at", "updated_at", "sla", "due_at"]


def _reassign_task_row(ds, task_id="T-1", *, type_="approval", status="waiting_approval",
                       assignee="u1", candidates=None, sla=None, due_at=None,
                       config=None):
    created = NOW - timedelta(hours=2)
    vals = [task_id, "SLA 测试任务", type_, status, "P2", "wms",
            "human", "direct", assignee,
            json.dumps(candidates or [assignee], ensure_ascii=False),
            json.dumps(config or {}, ensure_ascii=False),
            json.dumps({"doc_ref": "DOC-1"}, ensure_ascii=False), 1,
            "R-1", "DOC-1",
            "purchase_order" if type_ == "approval" else None,
            "u-sub", created.isoformat(timespec="seconds"),
            created.isoformat(timespec="seconds"),
            json.dumps(sla, ensure_ascii=False) if sla else None,
            due_at]
    ds.execute(
        "INSERT INTO tasks ({0}) VALUES ({1})".format(
            ", ".join(_COLS), ", ".join(["?"] * len(_COLS))), tuple(vals))
    return task_id


def _sla_cfg(seconds=3600, grace=0):
    return {"target_seconds": seconds, "warn_at_pct": 80, "alert_at_pct": 95,
            "grace_seconds": grace, "on_breach": None}


def _assignee(ds, task_id="T-1"):
    return ds.execute("SELECT executor_assignee FROM tasks WHERE id = ?",
                      (task_id,)).fetchall()[0][0]


def _tick(ds, now):
    from meta.core.task_tick import platform_tick
    return platform_tick(ds, now=now, dispatch=False, reclaim=False,
                         escalate=True, reconcile=False)


class TestSlaOpen:
    def test_TC_SLA_R_001_开单派生(self):
        from meta.services.approval_task_service import _resolve_sla

        cfg, due_at = _resolve_sla(
            {"steps": [{"step_no": 2, "sla_hours": 4},
                       {"step_no": 1, "sla_hours": 1.5}]}, NOW)
        assert cfg == {"target_seconds": 5400, "warn_at_pct": 80,
                       "alert_at_pct": 95, "grace_seconds": 0, "on_breach": None}
        assert due_at == (NOW + timedelta(seconds=5400)).isoformat(timespec="seconds")

        assert _resolve_sla({"steps": [{"step_no": 1}]}, NOW) == (None, None)
        assert _resolve_sla({"steps": []}, NOW) == (None, None)
        assert _resolve_sla({"steps": [{"step_no": 1, "sla_hours": 0}]}, NOW) == (None, None)

    def test_TC_SLA_R_002_开单落库(self, ds):
        from meta.core.task_sla import list_slas
        from meta.services.approval_task_service import _open_sla

        due = (NOW + timedelta(hours=1)).isoformat(timespec="seconds")
        _reassign_task_row(ds, sla=_sla_cfg(), due_at=due)
        _open_sla(ds, "T-1", NOW)

        rows = list_slas(ds, task_id="T-1", active_only=True)
        assert len(rows) == 1
        assert rows[0]["target_seconds"] == 3600
        assert rows[0]["due_at"] == due


class TestSlaReassign:
    def test_TC_SLA_R_003_未越线不改派(self, ds):
        due = (NOW + timedelta(hours=10)).isoformat(timespec="seconds")
        _reassign_task_row(ds, sla=_sla_cfg(3600 * 12), due_at=due,
                           config={"sla_on_breach": {"action": "reassign",
                                                     "fallback_assignee": "u9"}})
        from meta.core.task_sla import open_sla_for_task
        open_sla_for_task(ds, "T-1", start_at=NOW - timedelta(hours=1))

        result = _tick(ds, NOW)
        assert result["sla_reassigns"] == []
        assert _assignee(ds) == "u1"

    def test_TC_SLA_R_004_越线改派一次且幂等(self, ds):
        from meta.core.task_sla import list_slas, open_sla_for_task

        due = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        _reassign_task_row(ds, sla=_sla_cfg(3600), due_at=due,
                           config={"sla_on_breach": {"action": "reassign",
                                                     "fallback_assignee": "u9",
                                                     "reason": "审批超时兜底"}})
        open_sla_for_task(ds, "T-1", start_at=NOW - timedelta(hours=2))

        result = _tick(ds, NOW)
        assert result["counts"]["sla_reassigns"] == 1
        assert result["sla_reassigns"][0]["to_user"] == "u9"
        assert _assignee(ds) == "u9"
        sla_rows = list_slas(ds, task_id="T-1")
        assert sla_rows[0]["last_escalation_rung"] == 3

        result2 = _tick(ds, NOW)                       # 幂等：梯级已推进
        assert result2["sla_reassigns"] == []

        entries = ds.execute(
            "SELECT detail FROM task_worklogs WHERE task_id = ? AND summary = ?",
            ("T-1", "SLA 超时自动改派")).fetchall()
        assert entries and json.loads(entries[0][0])["action"] == "sla_reassign"

    def test_TC_SLA_R_005_默认关闭(self, ds):
        from meta.core.task_sla import open_sla_for_task

        due = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        _reassign_task_row(ds, sla=_sla_cfg(3600), due_at=due)   # 无 sla_on_breach
        open_sla_for_task(ds, "T-1", start_at=NOW - timedelta(hours=2))

        result = _tick(ds, NOW)
        assert result["escalations"][0]["rung"] == 3   # 越线仍然产生告警事件
        assert result["sla_reassigns"] == []
        assert _assignee(ds) == "u1"

    def test_TC_SLA_R_006_兜底人缺失或动作不符不改派(self, ds):
        from meta.core.task_sla import open_sla_for_task

        due = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        for cfg in ({"action": "reassign"},
                    {"action": "escalate_fallback", "fallback_assignee": "u9"}):
            ds.execute("DELETE FROM task_slas")
            ds.execute("DELETE FROM tasks")
            _reassign_task_row(ds, sla=_sla_cfg(3600), due_at=due,
                               config={"sla_on_breach": cfg})
            open_sla_for_task(ds, "T-1", start_at=NOW - timedelta(hours=2))
            result = _tick(ds, NOW)
            assert result["sla_reassigns"] == [], cfg
            assert _assignee(ds) == "u1"

    def test_TC_SLA_R_007_非审批任务同样生效(self, ds):
        from meta.core.task_sla import open_sla_for_task

        due = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        _reassign_task_row(ds, type_="story", status="in_progress",
                           sla=_sla_cfg(3600), due_at=due,
                           config={"sla_on_breach": {"action": "reassign",
                                                     "fallback_assignee": "u9"}})
        open_sla_for_task(ds, "T-1", start_at=NOW - timedelta(hours=2))

        result = _tick(ds, NOW)
        assert result["counts"]["sla_reassigns"] == 1
        assert _assignee(ds) == "u9"

    def test_TC_SLA_R_008_终态任务收集错误不中断(self, ds):
        from meta.core.task_sla import open_sla_for_task

        due = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
        _reassign_task_row(ds, status="done", sla=_sla_cfg(3600), due_at=due,
                           config={"sla_on_breach": {"action": "reassign",
                                                     "fallback_assignee": "u9"}})
        open_sla_for_task(ds, "T-1", start_at=NOW - timedelta(hours=2))

        result = _tick(ds, NOW)
        assert result["sla_reassigns"] == []
        assert any(e["stage"] == "sla_reassign" for e in result["errors"])
        assert _assignee(ds) == "u1"