# -*- coding: utf-8 -*-
"""任务收件箱 + 统一心跳 + 参与归并（A8 / A5 / M4-2）。

合并自 test_task_inbox / test_task_tick / test_task_participation。
三者均为 unit 标记；ds fixture 取并集共用（ds_no_sla 仍独立），
_task 按来源前缀改名（_inbox_task / _tick_task / _part_task）。

ALLOW_RAW_SQL: 测试替身直接建 tasks / task_events / task_slas 等平台内部表
并写 raw SQL；仅豁免本文件。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import pytest  # noqa: E402

pytestmark = pytest.mark.unit

import meta.core.task_tick as task_tick  # noqa: E402
from meta.core.task_inbox import BUCKETS, inbox_counts, inbox_query  # noqa: E402
from meta.core.task_tick import platform_tick  # noqa: E402
from meta.services.task_participation import (  # noqa: E402
    ParticipationConflictError,
    ParticipationPermissionError,
    decide_with_participation,
    participate,
    participations_view,
)

T0 = datetime(2026, 10, 2, 9, 0, 0)
NOW = "2026-11-15T09:00:00"


def _at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def _prepare_task_schema(source):
    """任务/事件/SLA/幂等/参与/委托表并集（模板只建一次）。"""
    from meta.core.task_delegation import ensure_delegation_tables
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_idempotency import ensure_idempotency_table
    from meta.core.task_participation import ensure_participation_tables
    from meta.core.task_schema import ensure_task_tables
    from meta.core.task_sla import ensure_sla_tables

    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_sla_tables(source)
    ensure_idempotency_table(source)
    ensure_participation_tables(source)
    ensure_delegation_tables(source)


@pytest.fixture(scope="module")
def _task_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_inbox_tpl", _prepare_task_schema)


@pytest.fixture()
def ds(tmp_path, _task_db_template):
    """独立临时平台库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(_task_db_template, tmp_path / "task_inbox.db")


# ===========================================================================
# 一、统一收件箱（原 test_task_inbox.py）
#
# 测试 meta.core.task_inbox（§9.4 / §12.1 A8 / Q1 行级可见性硬项）
#
# 覆盖目标：
#   1. 可见性 fail-closed：actor 空 / 无关者不可见；assignee / candidate / 创建者 / 角色→应用
#   2. 桶派生：todo / approval / agent_handoff / claimable / alert，每任务一条 + primary 优先级
#   3. 告警：SLA 越线任务进 alert 桶（primary 压过 todo）
#   4. 排序（updated desc → due asc）/ 过滤 / limit；counts 全量口径
#   5. 降级：无 SLA 表不崩；未知桶报错
# ===========================================================================

def _build(tmp_path, name, *, with_sla):
    from meta.core import db_backends as _db
    from meta.core.datasource import get_data_source
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_schema import ensure_task_tables

    if _db.resolve_test_backend() != _db.BACKEND_SQLITE:
        from meta.tests import test_db_support as _tds
        source = _tds.new_compat_conn(name)
    else:
        source = get_data_source("sqlite", database=str(tmp_path / name))
    with source.transaction():
        ensure_task_tables(source)
        ensure_task_event_tables(source)
        if with_sla:
            from meta.core.task_sla import ensure_sla_tables
            ensure_sla_tables(source)
    return source


@pytest.fixture()
def ds_no_sla(tmp_path):
    yield _build(tmp_path, "inbox_no_sla.db", with_sla=False)


def _inbox_task(ds, *, task_id, status="ready", type_="story", policy="direct",
                assignee=None, candidates=None, created_by="owner", app_id="wms",
                updated_at=None, due_at=None, executor_type="human",
                agent_session_id=None):
    cols = ["id", "title", "type", "status", "priority", "app_id",
            "executor_type", "assign_policy", "executor_assignee",
            "executor_candidates", "created_by", "due_at",
            "agent_session_id", "created_at", "updated_at"]
    vals = [task_id, "测试任务", type_, status, "normal", app_id,
            executor_type, policy, assignee,
            json.dumps(candidates) if candidates is not None else None,
            created_by,
            (due_at or updated_at or T0).isoformat(timespec="seconds"),
            agent_session_id,
            T0.isoformat(timespec="seconds"),
            (updated_at or T0).isoformat(timespec="seconds")]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    return task_id


def _sla(ds, *, task_id, target=1000, warn=80, alert=100, grace=5000):
    from meta.core.task_sla import open_sla
    return open_sla(ds, task_id=task_id, target_seconds=target,
                    warn_at_pct=warn, alert_at_pct=alert, grace_seconds=grace,
                    start_at=T0)


def _ids(result):
    return [e["task_id"] for e in result["entries"]]


# ─────────────────────────────────────────────────────────────────────────────
# 可见性（Q1 硬项）
# ─────────────────────────────────────────────────────────────────────────────

class TestVisibility:
    """TC-INBOX-001~003 行级可见性 fail-closed"""

    def test_TC_INBOX_001_无身份与无关者不可见(self, ds):
        _inbox_task(ds, task_id="T-MINE", assignee="u1", status="in_progress")
        _inbox_task(ds, task_id="T-OTHER", assignee="u2", created_by="u2",
                    status="in_progress")

        assert inbox_query(ds, actor=None)["total"] == 0      # fail-closed
        assert inbox_query(ds, actor="u9")["total"] == 0      # 无关者
        assert _ids(inbox_query(ds, actor="u1")) == ["T-MINE"]
        assert _ids(inbox_query(ds, actor="u2")) == ["T-OTHER"]

    def test_TC_INBOX_002_候选池可见为可抢单(self, ds):
        _inbox_task(ds, task_id="T-CLAIM", policy="claim", candidates=["u1"],
                    created_by="u2")

        result = inbox_query(ds, actor="u1")

        assert _ids(result) == ["T-CLAIM"]
        # [M4-3] 待办/待审放宽到候选池：认领前也进 todo（claimable 仍保留）
        assert result["entries"][0]["buckets"] == ["todo", "claimable"]

    def test_TC_INBOX_003_角色应用授权与app收窄(self, ds):
        _inbox_task(ds, task_id="T-APP", assignee="u2", created_by="u2",
                    app_id="wms", status="in_progress")
        _sla(ds, task_id="T-APP")                            # 900s → warn

        now = _at(900)
        # 无授权：u9 与 T-APP 无关 → 不可见（fail-closed）
        assert inbox_query(ds, actor="u9", now=now)["total"] == 0
        # 角色 → 应用授权命中 → 可见（alert 桶）
        granted = inbox_query(ds, actor="u9", now=now,
                              role_apps={"planner": ["wms"]},
                              actor_roles=["planner"])
        assert _ids(granted) == ["T-APP"]
        assert granted["entries"][0]["primary_bucket"] == "alert"
        # app_id 收窄：不匹配 → 0（即便授权）
        assert inbox_query(ds, actor="u9", now=now, app_id="tms",
                           role_apps={"planner": ["wms"]},
                           actor_roles=["planner"])["total"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# 桶派生
# ─────────────────────────────────────────────────────────────────────────────

class TestBuckets:
    """TC-INBOX-010~013 分区与 primary 优先级"""

    def test_TC_INBOX_010_桶派生每任务一条(self, ds):
        _inbox_task(ds, task_id="T-TODO", assignee="u1", status="in_progress")
        _inbox_task(ds, task_id="T-APPR", assignee="u1", status="ready",
                    type_="approval")
        _inbox_task(ds, task_id="T-CLAIM", policy="claim", candidates=["u1"])
        _inbox_task(ds, task_id="T-HANDOFF", assignee="u1", status="ready",
                    executor_type="human", agent_session_id="S-1")

        result = inbox_query(ds, actor="u1")
        entries = {e["task_id"]: e for e in result["entries"]}

        assert len(result["entries"]) == 4                 # 每任务一条
        assert entries["T-TODO"]["buckets"] == ["todo"]
        assert entries["T-APPR"]["buckets"] == ["approval", "todo"]
        assert entries["T-APPR"]["primary_bucket"] == "approval"
        assert entries["T-CLAIM"]["buckets"] == ["todo", "claimable"]
        assert entries["T-HANDOFF"]["buckets"] == ["todo", "agent_handoff"]
        assert entries["T-HANDOFF"]["is_handoff"] is True
        assert result["counts"] == {"alert": 0, "approval": 1, "todo": 4,
                                    "agent_handoff": 1, "claimable": 1,
                                    "total": 4}

    def test_TC_INBOX_011_告警桶primary压过todo(self, ds):
        _inbox_task(ds, task_id="T-1", assignee="u1", status="in_progress")
        _sla(ds, task_id="T-1")                            # warn 梯级

        result = inbox_query(ds, actor="u1", now=_at(900))
        entry = result["entries"][0]

        assert entry["buckets"] == ["alert", "todo"]
        assert entry["primary_bucket"] == "alert"
        assert entry["alert"]["rung_name"] == "warn"
        assert result["counts"]["alert"] == 1
        assert result["counts"]["todo"] == 1

    def test_TC_INBOX_012_无待办关系不出现(self, ds):
        # 创建者可见但无待办关系 → 不进收件箱（收件箱=待办聚合，不是任务列表）
        _inbox_task(ds, task_id="T-BARE", assignee="u2", created_by="owner",
                    status="in_progress")

        assert inbox_query(ds, actor="owner")["total"] == 0
        # 无关状态 / 终态任务天然不出现
        _inbox_task(ds, task_id="T-DONE", assignee="u1", status="done")
        _inbox_task(ds, task_id="T-PEND", assignee="u1", status="pending")
        assert inbox_query(ds, actor="u1")["total"] == 0

    def test_TC_INBOX_013_waiting_approval只在待审口径(self, ds):
        _inbox_task(ds, task_id="T-W", assignee="u1", status="waiting_approval",
                    type_="approval")
        _inbox_task(ds, task_id="T-W2", assignee="u1", status="waiting_approval",
                    type_="story")

        result = inbox_query(ds, actor="u1")
        entries = {e["task_id"]: e for e in result["entries"]}

        assert entries["T-W"]["buckets"] == ["approval"]   # 待审口径含等待审批
        assert "T-W2" not in entries                       # 普通任务不进 todo


# ─────────────────────────────────────────────────────────────────────────────
# 排序 / 过滤 / 降级
# ─────────────────────────────────────────────────────────────────────────────

class TestQuery:
    """TC-INBOX-020~023 排序、过滤、limit、降级"""

    def test_TC_INBOX_020_排序与分页(self, ds):
        _inbox_task(ds, task_id="T-OLD", assignee="u1", status="in_progress",
                    updated_at=T0)
        _inbox_task(ds, task_id="T-NEW", assignee="u1", status="in_progress",
                    updated_at=_at(60))
        _inbox_task(ds, task_id="T-MID", assignee="u1", status="in_progress",
                    updated_at=_at(30))

        result = inbox_query(ds, actor="u1")

        assert _ids(result) == ["T-NEW", "T-MID", "T-OLD"]  # updated desc

    def test_TC_INBOX_021_bucket过滤只看收窄counts全量(self, ds):
        _inbox_task(ds, task_id="T-TODO", assignee="u1", status="in_progress")
        _inbox_task(ds, task_id="T-CLAIM", policy="claim", candidates=["u1"])

        filtered = inbox_query(ds, actor="u1", bucket="claimable", limit=1)

        assert _ids(filtered) == ["T-CLAIM"]
        # [M4-3] T-CLAIM 也是候选（进 todo），故 todo 计数=2
        assert filtered["counts"]["todo"] == 2     # counts 全量口径
        assert filtered["counts"]["total"] == 2

    def test_TC_INBOX_022_limit截断(self, ds):
        _inbox_task(ds, task_id="T-1", assignee="u1", status="in_progress",
                    updated_at=_at(30))
        _inbox_task(ds, task_id="T-2", assignee="u1", status="in_progress",
                    updated_at=_at(20))

        limited = inbox_query(ds, actor="u1", limit=1)

        assert _ids(limited) == ["T-1"]
        assert limited["counts"]["total"] == 2

    def test_TC_INBOX_023_无SLA表降级不崩(self, ds_no_sla):
        _inbox_task(ds_no_sla, task_id="T-1", assignee="u1", status="in_progress")

        result = inbox_query(ds_no_sla, actor="u1")

        assert _ids(result) == ["T-1"]             # 告警侧缺失按无告警降级
        assert result["entries"][0]["alert"] is None
        assert result["counts"]["alert"] == 0

    def test_TC_INBOX_024_未知桶报错(self, ds):
        with pytest.raises(ValueError):
            inbox_query(ds, actor="u1", bucket="weird")

    def test_TC_INBOX_025_counts接口与query一致(self, ds):
        _inbox_task(ds, task_id="T-1", assignee="u1", status="in_progress")
        _inbox_task(ds, task_id="T-2", policy="claim", candidates=["u1"])

        assert inbox_counts(ds, actor="u1") == inbox_query(ds, actor="u1")["counts"]
        assert BUCKETS == ("alert", "approval", "todo", "agent_handoff", "claimable")


class TestDetailContract:
    def test_TC_INBOX_030_详情返回审批快照与单据引用(self, ds):
        """[M2] 抽屉审批链/动作/跳转的唯一数据源：详情必须带快照与拆列引用。"""
        from meta.core.task_inbox import task_detail

        _inbox_task(ds, task_id="T-AP", type_="approval", status="waiting_approval",
                    assignee="u-owner", candidates=[])
        snapshot = {"policy_code": "po_high", "policy_version": 3,
                    "steps": [{"step_no": 1, "approver_type": "role"}]}
        ds.execute(
            "UPDATE tasks SET inputs = ?, executor_config = ?, doc_ref_type = ?, "
            "doc_ref_id = ?, doc_ref = ?, stage_no = ? WHERE id = ?",
            (json.dumps({"policy_snapshot": snapshot}),
             json.dumps({"decision_actions": {"approve": "purchase_order.approve"}}),
             "purchase_order", "PO-9", "PO-9", 2, "T-AP"),
        )

        task = task_detail(ds, "T-AP", actor="u-owner")

        assert task["inputs"]["policy_snapshot"]["policy_code"] == "po_high"
        assert task["executor_config"]["decision_actions"]["approve"] == "purchase_order.approve"
        assert (task["doc_ref_type"], task["doc_ref_id"]) == ("purchase_order", "PO-9")
        # [M5] 阶段序号随详情返回（前端「阶段 N/M」唯一数据源）
        assert task["stage_no"] == 2


# ===========================================================================
# 二、统一心跳（原 test_task_tick.py）
#
# 测试 meta.core.task_tick（§12.1 A5 / §8.2 / §7.6）
#
# 覆盖目标：
#   1. 三段联动：direct 派工 / claim 超时回收 / SLA 梯队告警（一次心跳全产出）
#   2. 幂等：重复 tick 不重复派工、不重复回收、不重复告警
#   3. 隔离：单任务失败收集进 errors，其余照常；段级异常不中断后续段
#   4. 开关：分段关闸（运维排查用）
# ===========================================================================

def _tick_task(ds, *, task_id="T-1", status="ready", policy="direct",
               assignee=None, candidates=None, claim_timeout=300):
    cols = ["id", "title", "type", "status", "executor_type", "assign_policy",
            "executor_assignee", "executor_candidates", "claim_timeout_seconds",
            "created_at", "updated_at"]
    vals = [task_id, "测试任务", "automation", status, "human", policy,
            assignee, json.dumps(candidates) if candidates is not None else None,
            claim_timeout, T0.isoformat(timespec="seconds"),
            T0.isoformat(timespec="seconds")]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    return task_id


def _status(ds, task_id):
    return ds.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchall()[0][0]


# ─────────────────────────────────────────────────────────────────────────────
# 编排
# ─────────────────────────────────────────────────────────────────────────────

class _FakeBridge:
    """通知桥替身：只记录调用，避免 tick 依赖真实消息中心表。"""

    published = []

    def __init__(self, data_source=None):
        self.data_source = data_source

    def publish_task_event(self, task_id, event_type, *args, **kwargs):
        _FakeBridge.published.append((task_id, event_type, kwargs))
        return True


def _claim_event(ds, task_id, actor):
    """写 ready→claimed 事件：超时扫描只认事件账（D26）。"""
    from meta.core.task_event_schema import record_transition
    record_transition(ds, task_id=task_id, from_status="ready",
                      to_status="claimed", actor=actor, actor_kind="human",
                      reason="测试认领", occurred_at=_at(0))


class TestTick:
    """TC-TICK-001~005 心跳编排"""

    def test_TC_TICK_001_三段联动(self, ds, monkeypatch):
        import meta.core.hook_registry as hook_registry
        monkeypatch.setattr(hook_registry, "get_hook", lambda name: _FakeBridge)
        _FakeBridge.published = []
        _tick_task(ds, task_id="T-A", policy="direct", assignee="u1")      # 待派工
        _tick_task(ds, task_id="T-B", policy="claim", status="claimed",
                   assignee="u2", candidates=["u2"])                       # 待回收
        _claim_event(ds, "T-B", "u2")
        _tick_task(ds, task_id="T-C", policy="claim", candidates=["u3"])   # claim 不派工
        _sla(ds, task_id="T-SLA", target=1000, warn=80, grace=5000)   # 900s → warn

        result = platform_tick(ds, now=_at(900))

        assert [d["task_id"] for d in result["dispatched"]] == ["T-A"]
        assert result["dispatched"][0]["assignee"] == "u1"
        assert _status(ds, "T-A") == "claimed"
        assert [x["task_id"] for x in result["reclaimed"]] == ["T-B"]
        assert _status(ds, "T-B") == "ready"
        assert _status(ds, "T-C") == "ready"      # claim 策略不派工
        assert len(result["escalations"]) == 1
        esc = result["escalations"][0]
        assert esc["task_id"] == "T-SLA"
        assert esc["rung_name"] == "warn"
        assert esc["action"] == "notify"
        assert result["errors"] == []
        # 回收事件回流消息中心：state_changed + claim_reclaimed
        assert any(t == "T-B" and e == "state_changed"
                   and k.get("idempotency_key", "").startswith(
                       "task:T-B:claim_reclaimed:")
                   for t, e, k in _FakeBridge.published)
        assert result["counts"] == {"dispatched": 1, "reclaimed": 1,
                                    "escalations": 1, "sla_reassigns": 0,
                                    "reconciliations": 0,
                                    "activity_due_reminders": 0,
                                    "overdue_claim_reminders": 0, "errors": 0}

    def test_TC_TICK_002_重复tick幂等(self, ds, monkeypatch):
        import meta.core.hook_registry as hook_registry
        monkeypatch.setattr(hook_registry, "get_hook", lambda name: _FakeBridge)
        _tick_task(ds, task_id="T-A", policy="direct", assignee="u1")
        _tick_task(ds, task_id="T-B", policy="claim", status="claimed",
                   assignee="u2", candidates=["u2"])
        _claim_event(ds, "T-B", "u2")
        _sla(ds, task_id="T-SLA")

        first = platform_tick(ds, now=_at(900))
        second = platform_tick(ds, now=_at(900))

        assert first["counts"] == {"dispatched": 1, "reclaimed": 1,
                                   "escalations": 1, "sla_reassigns": 0,
                                   "reconciliations": 0,
                                   "activity_due_reminders": 0,
                                   "overdue_claim_reminders": 0, "errors": 0}
        assert second["counts"] == {"dispatched": 0, "reclaimed": 0,
                                    "escalations": 0, "sla_reassigns": 0,
                                    "reconciliations": 0,
                                    "activity_due_reminders": 0,
                                    "overdue_claim_reminders": 0, "errors": 0}

    def test_TC_TICK_003_单任务失败隔离(self, ds, monkeypatch):
        _tick_task(ds, task_id="T-OK", policy="direct", assignee="u1")
        _tick_task(ds, task_id="T-BAD", policy="direct", assignee="u2")

        real = task_tick.resolve_assignment

        def fake(data_source, task_id, *, now=None):
            if task_id == "T-BAD":
                raise RuntimeError("boom")
            return real(data_source, task_id, now=now)

        monkeypatch.setattr(task_tick, "resolve_assignment", fake)

        result = platform_tick(ds, now=_at(0))

        assert sorted(d["task_id"] for d in result["dispatched"]) == ["T-OK"]
        assert len(result["errors"]) == 1
        assert result["errors"][0]["stage"] == "dispatch"
        assert result["errors"][0]["task_id"] == "T-BAD"
        assert _status(ds, "T-OK") == "claimed"
        assert _status(ds, "T-BAD") == "ready"    # 失败任务未被误改，下轮自愈

    def test_TC_TICK_004_段开关(self, ds):
        _tick_task(ds, task_id="T-A", policy="direct", assignee="u1")

        result = platform_tick(ds, now=_at(0), dispatch=False,
                               reclaim=False, escalate=False)

        assert result["counts"] == {"dispatched": 0, "reclaimed": 0,
                                    "escalations": 0, "sla_reassigns": 0,
                                    "reconciliations": 0,
                                    "activity_due_reminders": 0,
                                    "overdue_claim_reminders": 0, "errors": 0}
        assert _status(ds, "T-A") == "ready"

    def test_TC_TICK_005_段级异常不中断(self, ds, monkeypatch):
        _tick_task(ds, task_id="T-A", policy="direct", assignee="u1")

        def boom(*args, **kwargs):
            raise RuntimeError("reclaim down")

        monkeypatch.setattr(task_tick, "scan_claim_timeouts", boom)

        result = platform_tick(ds, now=_at(0))

        assert result["counts"]["dispatched"] == 1   # 前一/后一段照常
        assert _status(ds, "T-A") == "claimed"
        assert any(e["stage"] == "reclaim" for e in result["errors"])

    def test_TC_TICK_010_对账段发现done无回执(self, ds):
        ds.execute(
            "INSERT INTO tasks (id, title, type, status, executor_type, "
            "created_at, updated_at) VALUES (?, ?, 'approval', 'done', 'system', ?, ?)",
            ("T-B3", "审批任务", T0.isoformat(timespec="seconds"),
             T0.isoformat(timespec="seconds")),
        )

        result = platform_tick(ds, now=_at(0))

        assert [f["kind"] for f in result["reconciliations"]] == ["done_without_effect"]
        assert result["counts"]["reconciliations"] == 1
        assert result["errors"] == []          # 发现是「产出」不是「错误」

    def test_TC_TICK_011_对账段可关闸(self, ds):
        ds.execute(
            "INSERT INTO tasks (id, title, type, status, executor_type, "
            "created_at, updated_at) VALUES (?, ?, 'approval', 'done', 'system', ?, ?)",
            ("T-B3", "审批任务", T0.isoformat(timespec="seconds"),
             T0.isoformat(timespec="seconds")),
        )

        result = platform_tick(ds, now=_at(0), reconcile=False)

        assert result["reconciliations"] == []
        assert result["counts"]["reconciliations"] == 0

    def test_TC_TICK_012_对账段异常隔离(self, ds, monkeypatch):
        _tick_task(ds, task_id="T-A", policy="direct", assignee="u1")

        def boom(*a, **k):
            raise RuntimeError("reconcile down")

        monkeypatch.setattr(task_tick, "reconcile_effects", boom)

        result = platform_tick(ds, now=_at(0))

        assert result["counts"]["dispatched"] == 1        # 其余段照常
        assert any(e["stage"] == "reconcile" for e in result["errors"])


# ─────────────────────────────────────────────────────────────────────────────
# 调度挂载适配（A5 接入 TaskScheduler）
# ─────────────────────────────────────────────────────────────────────────────

class TestPlatformTickHandler:
    """TC-TICK-006~008 调度挂载：handler 适配 + 种子行"""

    def test_TC_TICK_006_handler适配(self, ds):
        from meta.handlers.platform_handlers import PlatformTickHandler

        _tick_task(ds, task_id="T-A", policy="direct", assignee="u1")

        result = PlatformTickHandler().execute({}, {'data_source': ds})

        assert result.success is True
        assert result.data["counts"]["dispatched"] == 1
        assert _status(ds, "T-A") == "claimed"

    def test_TC_TICK_007_errors时success为False(self, ds, monkeypatch):
        from meta.handlers.platform_handlers import PlatformTickHandler

        _tick_task(ds, task_id="T-BAD", policy="direct", assignee="u1")

        def boom(data_source, task_id, *, now=None):
            raise RuntimeError("boom")

        monkeypatch.setattr(task_tick, "resolve_assignment", boom)

        result = PlatformTickHandler().execute({}, {'data_source': ds})

        assert result.success is False
        assert result.data["errors"][0]["stage"] == "dispatch"

    def test_TC_TICK_008_平台心跳由调度器常量承载(self, ds):
        """[P1 替换路径 第 3 项] platform_tick 的调度不再落 scheduled_tasks 行，
        改由 PlatformScheduler.PLATFORM_JOBS 内嵌承载。"""
        from meta.core.cron_parser import CronParser
        from meta.core.platform_scheduler import PLATFORM_JOBS
        from meta.scripts.init_task_seed import init_task_seed_data

        init_task_seed_data(ds)

        # 第3项后：预制初始化不再建 scheduled_tasks 表（v155 已退役）
        tables = ds.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name = 'scheduled_tasks'"
        ).fetchall()
        assert not tables, "scheduled_tasks 已退役（v155），seed 不应再建表"

        # cron 由调度器常量承载，表达式须能被实际调度器解析
        job = next(j for j in PLATFORM_JOBS if j['code'] == 'platform_tick')
        assert job['handler'] == 'platform_tick'   # 与 server.py 注册名一致
        assert job['trigger_mode'] == 'cron'
        assert job['enabled'] is True
        assert CronParser().get_next(job['schedule'], T0) is not None


# ===========================================================================
# 三、参与归并与加签（原 test_task_participation.py）
#
# M4-2 参与归并与加签（spec §8.3）— 任务域通用能力，审批只是第一消费者
#
# 覆盖:
#   1. 加签 = 新增 `role='added', outcome='pending'` 行 + candidates 双写（同事务）
#   2. `require_all=true` → completion_mode='all' + worklog（action=completion_mode）
#   3. 准入 fail-closed：无准入 403；终态 409
#   4. `any` 模式：一票通过（BO 调用一次），其他参与人仍 pending
#   5. `all` 模式：未齐 → `partially_approved` + remaining，无副作用；齐了才调 BO
#   6. `all` 模式任一 reject → 立即失败，其余 pending 转 skipped
#   7. 重复投票 / 非参与人 → 409
#   8. 非审批任务 all 模式同逻辑但不调 BO（effect_applied=False，任务状态不变）
#   9. 审批参与人缺 `{bo}:approve` → 403
#  10. 参与进度视图 + API 可见性（无权 404）
#  11. 委托代投票：写 decided_by/on_behalf_of；受托人是提交人 → 409（四眼）
# ===========================================================================

@pytest.fixture()
def registry():
    from meta.core.bo_action_registry import bo_action_registry

    saved = dict(bo_action_registry._actions)
    bo_action_registry.clear()
    yield bo_action_registry
    bo_action_registry._actions.clear()
    bo_action_registry._actions.update(saved)


def _register(registry, action_id, handler):
    registry.register(action_id, handler, description="M4-2 测试 action",
                      object_type="*", category="business",
                      input_schema={"type": "object", "properties": {}})


def _ok_handler(new_status="approved", calls=None):
    def _h(payload, context):
        if calls is not None:
            calls.append(context)
        return {"success": True,
                "data": {"new_status": new_status, "doc_ref": "DOC-1"}}

    return _h


def _part_task(ds, *, task_id="T-1", type_="approval", status="waiting_approval",
               mode="any", participants=None, assignee=None, created_by="u-sub",
               with_actions=True, app_id="wms", extra_config=None):
    config = {"completion_mode": mode}
    if extra_config:
        config.update(extra_config)
    if with_actions:
        config["decision_actions"] = {
            "approve": "demo.approve", "reject": "demo.reject"}
    candidates = list(participants or [])
    cols = ["id", "title", "type", "status", "priority", "app_id",
            "executor_type", "assign_policy", "executor_assignee",
            "executor_candidates", "executor_config", "inputs", "attempt",
            "workflow_run_id", "doc_ref", "doc_ref_type", "created_by",
            "created_at", "updated_at"]
    vals = [task_id, "测试任务", type_, status, "P2", app_id, "human", "claim",
            assignee, json.dumps(candidates, ensure_ascii=False),
            json.dumps(config, ensure_ascii=False),
            json.dumps({"doc_ref": "DOC-1"}, ensure_ascii=False), 1, "R-1",
            "DOC-1", "purchase_order" if type_ == "approval" else None,
            created_by, NOW, NOW]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    if participants:
        from meta.core.task_participation import seed_participants
        with ds.transaction():
            seed_participants(ds, task_id, participants, created_by=created_by)
    return task_id


def _task_row(ds, task_id="T-1"):
    row = ds.execute(
        "SELECT status, executor_candidates, executor_config FROM tasks WHERE id = ?",
        (task_id,)).fetchall()[0]
    return {"status": row[0],
            "candidates": json.loads(row[1] or "[]"),
            "config": json.loads(row[2] or "{}")}


def _parts(ds, task_id="T-1"):
    from meta.core.task_participation import list_participations
    return {r["participant"]: r for r in list_participations(ds, task_id)}


def _worklogs(ds, task_id="T-1"):
    return ds.execute(
        "SELECT entry_type, actor, summary, detail FROM task_worklogs "
        "WHERE task_id = ? ORDER BY created_at DESC", (task_id,)).fetchall()


class TestParticipate:
    """TC-PART-001~003 加签"""

    def test_TC_PART_001_加签写参与行并与候选池双写(self, ds):
        _part_task(ds, task_id="T-1", participants=["u1", "u2"])

        out = participate(ds, "T-1", actor="u1", participant="u3",
                          comment="补设计评审", now=NOW)

        assert out["completion_mode"] == "any"
        assert out["counts"]["pending"] == 3
        parts = _parts(ds)
        assert parts["u3"]["role"] == "added"
        assert parts["u3"]["outcome"] == "pending"
        assert parts["u3"]["comment"] == "补设计评审"
        row = _task_row(ds)
        assert row["candidates"] == ["u1", "u2", "u3"]     # R8 双写
        assert row["status"] == "waiting_approval"         # 状态不由加签迁移

    def test_TC_PART_002_require_all转会签并留痕(self, ds):
        _part_task(ds, task_id="T-1", participants=["u1"])

        out = participate(ds, "T-1", actor="u1", require_all=True, now=NOW)

        assert out["completion_mode"] == "all"
        assert _task_row(ds)["config"]["completion_mode"] == "all"
        logs = [r for r in _worklogs(ds) if r[0] == "note"]
        detail = json.loads(logs[0][3])
        assert detail["action"] == "completion_mode"
        assert detail["from"] == "any" and detail["to"] == "all"

    def test_TC_PART_003_无准入与终态(self, ds):
        _part_task(ds, task_id="T-1", participants=["u1"])
        with pytest.raises(ParticipationPermissionError):
            participate(ds, "T-1", actor="u9")

        _part_task(ds, task_id="T-2", status="done", participants=["u1"])
        with pytest.raises(ParticipationConflictError):
            participate(ds, "T-2", actor="u1")

    def test_TC_PART_013_加签人收件箱可见(self, ds):
        from meta.core.task_inbox import inbox_query

        _part_task(ds, task_id="T-1", participants=["u1"])
        participate(ds, "T-1", actor="u1", participant="u3", now=NOW)

        result = inbox_query(ds, actor="u3")
        assert [e["task_id"] for e in result["entries"]] == ["T-1"]


class TestMergeDecision:
    """TC-PART-004~009 决策归并"""

    def test_TC_PART_004_any模式一票通过(self, ds, registry):
        calls = []
        _register(registry, "demo.approve", _ok_handler(calls=calls))
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _part_task(ds, task_id="T-1", mode="any", participants=["u1", "u2"])

        out = decide_with_participation(
            ds, "T-1", decision="approve", actor="u1",
            reviewer_permission=True, now=NOW)

        assert out["status"] == "completed"
        assert out["task_status"] == "done"
        assert len(calls) == 1
        parts = _parts(ds)
        assert parts["u1"]["outcome"] == "accepted"
        assert parts["u2"]["outcome"] == "pending"

    def test_TC_PART_005_all模式未齐无副作用(self, ds, registry):
        calls = []
        _register(registry, "demo.approve", _ok_handler(calls=calls))
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _part_task(ds, task_id="T-1", mode="all", participants=["u1", "u2", "u3"])

        first = decide_with_participation(
            ds, "T-1", decision="approve", actor="u1",
            reviewer_permission=True, now=NOW)
        assert first["status"] == "partially_approved"
        assert first["remaining"] == ["u2", "u3"]
        assert calls == []                                  # 不调 BO
        assert _task_row(ds)["status"] == "waiting_approval"
        assert [v["participant"] for v in first["votes"]] == ["u1"]

        second = decide_with_participation(
            ds, "T-1", decision="approve", actor="u2",
            reviewer_permission=True, now=NOW)
        assert second["remaining"] == ["u3"] and calls == []

        third = decide_with_participation(
            ds, "T-1", decision="approve", actor="u3",
            reviewer_permission=True, now=NOW)
        assert third["status"] == "completed"
        assert third["task_status"] == "done"
        assert len(calls) == 1
        assert third["remaining"] == []

    def test_TC_PART_006_all模式任一驳回即失败(self, ds, registry):
        calls = []
        _register(registry, "demo.approve", _ok_handler(calls=calls))
        _register(registry, "demo.reject", _ok_handler("rejected", calls=calls))
        _part_task(ds, task_id="T-1", mode="all", participants=["u1", "u2", "u3"])

        out = decide_with_participation(
            ds, "T-1", decision="reject", actor="u2",
            reviewer_permission=True, now=NOW)

        assert out["status"] == "completed"
        assert out["task_status"] == "failed"
        assert len(calls) == 1
        parts = _parts(ds)
        assert parts["u2"]["outcome"] == "rejected"
        assert parts["u1"]["outcome"] == "skipped"
        assert parts["u3"]["outcome"] == "skipped"

    def test_TC_PART_007_重复投票与非参与人(self, ds, registry):
        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _part_task(ds, task_id="T-1", mode="all", participants=["u1", "u2"])

        decide_with_participation(ds, "T-1", decision="approve", actor="u1",
                                  reviewer_permission=True, now=NOW)
        with pytest.raises(ParticipationConflictError):
            decide_with_participation(ds, "T-1", decision="approve", actor="u1",
                                      reviewer_permission=True, now=NOW)
        with pytest.raises(ParticipationConflictError):
            decide_with_participation(ds, "T-1", decision="approve", actor="u9",
                                      reviewer_permission=True, now=NOW)

    def test_TC_PART_008_非审批任务all模式不调BO(self, ds):
        _part_task(ds, task_id="S-1", type_="story", status="in_progress",
                   mode="all", participants=["u1", "u2"], with_actions=False)

        first = decide_with_participation(
            ds, "S-1", decision="approve", actor="u1", now=NOW)
        assert first["status"] == "partially_approved"
        assert first["remaining"] == ["u2"]

        second = decide_with_participation(
            ds, "S-1", decision="approve", actor="u2", now=NOW)
        assert second["status"] == "completed"
        assert second["effect_applied"] is False
        assert _task_row(ds, "S-1")["status"] == "in_progress"   # 状态机不动

    def test_TC_PART_009_审批参与人缺权限403(self, ds):
        _part_task(ds, task_id="T-1", participants=["u1"])
        with pytest.raises(ParticipationPermissionError):
            decide_with_participation(ds, "T-1", decision="approve", actor="u1",
                                      reviewer_permission=False, now=NOW)


class TestParticipationView:
    """TC-PART-010 进度视图与 API 可见性"""

    def test_TC_PART_010_视图与无权404(self, ds):
        _part_task(ds, task_id="T-1", participants=["u1", "u2"])
        participate(ds, "T-1", actor="u1", participant="u3", now=NOW)

        view = participations_view(ds, "T-1")
        assert view["completion_mode"] == "any"
        assert view["counts"]["pending"] == 3
        assert view["remaining"] == ["u1", "u2", "u3"]

        from meta.api.task_participation_api import task_participations_service
        payload, code = task_participations_service(
            "T-1", user={"user_id": "u1", "permissions": []}, data_source=ds)
        assert code == 200 and payload["data"]["counts"]["pending"] == 3

        payload, code = task_participations_service(
            "T-1", user={"user_id": "u9", "permissions": []}, data_source=ds)
        assert code == 404


class TestDelegatedVote:
    """TC-PART-011 委托代投票（M4-3 预留接线）"""

    def test_TC_PART_011_受托人代投票留痕(self, ds, registry):
        from meta.core.task_delegation import create_delegation

        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _part_task(ds, task_id="T-1", mode="all", participants=["u1", "u2"])
        with ds.transaction():
            create_delegation(ds, delegator="u1", delegate="u9",
                              scope_type="any", now=NOW)

        out = decide_with_participation(
            ds, "T-1", decision="approve", actor="u9",
            reviewer_permission=True, now="2026-11-15T10:00:00")

        assert out["status"] == "partially_approved"
        assert out["remaining"] == ["u2"]
        row = _parts(ds)["u1"]
        assert row["outcome"] == "accepted"
        assert row["decided_by"] == "u9"
        assert row["on_behalf_of"] == "u1"

    def test_TC_PART_012_受托人是提交人409四眼(self, ds):
        from meta.core.task_delegation import create_delegation

        _part_task(ds, task_id="T-2", participants=["u1"], created_by="u9")
        with ds.transaction():
            create_delegation(ds, delegator="u1", delegate="u9",
                              scope_type="any", now=NOW)

        with pytest.raises(ParticipationConflictError):
            decide_with_participation(
                ds, "T-2", decision="approve", actor="u9",
                reviewer_permission=True, now="2026-11-15T10:00:00")


class TestQuorum:
    """TC-PART-014 quorum：N 中 M 通过（spec §9.4）"""

    def test_TC_PART_014_quorum达标即结算(self, ds, registry):
        calls = []
        _register(registry, "demo.approve", _ok_handler(calls=calls))
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _part_task(ds, task_id="T-1", mode="all", participants=["u1", "u2", "u3"],
                   extra_config={"quorum_required": 2})

        first = decide_with_participation(
            ds, "T-1", decision="approve", actor="u1",
            reviewer_permission=True, now=NOW)
        assert first["status"] == "partially_approved"
        assert first["remaining"] == ["u2", "u3"]
        assert first["quorum_required"] == 2
        assert calls == []                                   # 未达下限不调 BO

        second = decide_with_participation(
            ds, "T-1", decision="approve", actor="u2",
            reviewer_permission=True, now=NOW)
        assert second["status"] == "completed"
        assert len(calls) == 1
        parts = _parts(ds)
        assert parts["u1"]["outcome"] == "accepted"
        assert parts["u2"]["outcome"] == "accepted"
        assert parts["u3"]["outcome"] == "skipped"           # 达标后未投票者作废


class TestNotifyReadOnly:
    """TC-PART-015~016 知会人只读（spec §9.4 / M5-4）"""

    def _seed_notify(self, ds):
        from meta.core.task_participation import seed_participants
        _part_task(ds, task_id="T-1", participants=["u1"])
        with ds.transaction():
            seed_participants(ds, "T-1", ["u2"], role="notify", created_by="u-sub")

    def test_TC_PART_015_知会人不能加签(self, ds):
        self._seed_notify(ds)
        with pytest.raises(ParticipationPermissionError, match="只读"):
            participate(ds, "T-1", actor="u2")

    def test_TC_PART_016_知会人不能投票(self, ds, registry):
        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        self._seed_notify(ds)
        with pytest.raises(ParticipationConflictError, match="只读"):
            decide_with_participation(
                ds, "T-1", decision="approve", actor="u2",
                reviewer_permission=True, now=NOW)


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
