from meta.tests import test_db_support as _tds
# -*- coding: utf-8 -*-
"""任务归属：分配/认领 + 改派 + 委托（A4 / M4-1 / M4-3）。

合并自 test_task_assignment / test_task_reassign / test_task_delegation。
三者均为 unit 标记，ds fixture 取并集共用；_task helper 按来源前缀改名
（_assign_task / _reassign_task / _deleg_task）以避免三套签名冲突。

ALLOW_RAW_SQL: 测试替身直接建 tasks / task_events / task_participations 等
平台内部表并写 raw SQL；仅豁免本文件。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import pytest  # noqa: E402

pytestmark = pytest.mark.unit


# ===========================================================================
# 一、分配与认领（原 test_task_assignment.py）
#
# 测试 meta.core.task_assignment（§8.2 决策树 / §12.1 A4 / §13 R5）
#
# 覆盖目标：
#   1. direct：锁定 assignee（ready→claimed + 事件账）
#   2. claim：投递候选池不锁人；候选命中方可认领
#   3. 门禁：非候选 / 非 claim 策略 / 非 ready / 三策略关闸 / 未知策略 → 拒绝
#   4. 并发：条件 UPDATE 抢单，第二个失败
#   5. 回收：超 claim_timeout 自动 claimed→ready + 清 assignee；未超时不动
#   6. 反查：list_claimable 按候选池过滤
# ===========================================================================

from meta.core.task_assignment import (  # noqa: E402
    DEFAULT_ASSIGN_POLICY,
    DEFERRED_POLICIES,
    ENABLED_POLICIES,
    POLICY_BEHAVIORS,
    AssignmentError,
    claim_task,
    is_candidate,
    list_claimable,
    release_claim,
    resolve_assignment,
    scan_claim_timeouts,
)

def _prepare_assignment_schema(source):
    """任务/事件/幂等/参与/委托表并集（模板只建一次）。"""
    from meta.core.task_delegation import ensure_delegation_tables
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_idempotency import ensure_idempotency_table
    from meta.core.task_participation import ensure_participation_tables
    from meta.core.task_schema import ensure_task_tables

    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_idempotency_table(source)
    ensure_participation_tables(source)
    ensure_delegation_tables(source)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _assignment_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_assignment_tpl", _prepare_assignment_schema)


@pytest.fixture()
def ds(tmp_path, _assignment_db_template):
    """独立临时平台库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(
        _assignment_db_template, tmp_path / "task_assignment.db")


T0 = datetime(2026, 10, 2, 9, 0, 0)


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _assign_task(ds, *, task_id="T-1", status="ready", policy="direct",
                 assignee=None, candidates=None, claim_timeout=300, run_id="R-1"):
    cols = ["id", "title", "type", "status", "executor_type", "assign_policy",
            "executor_assignee", "executor_candidates", "claim_timeout_seconds",
            "workflow_run_id", "created_at", "updated_at"]
    vals = [task_id, "测试任务", "automation", status, "human", policy,
            assignee, json.dumps(candidates) if candidates is not None else None,
            claim_timeout, run_id, T0.isoformat(timespec="seconds"),
            T0.isoformat(timespec="seconds")]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    return task_id


def _status(ds, task_id):
    return ds.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchall()[0][0]


def _assignee(ds, task_id):
    return ds.execute("SELECT executor_assignee FROM tasks WHERE id = ?",
                      (task_id,)).fetchall()[0][0]


def _count(ds, table, where="1=1", params=()):
    return ds.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchall()[0][0]


def _events(ds, task_id):
    return ds.execute(
        "SELECT from_status, to_status, actor FROM task_events WHERE task_id = ? "
        "ORDER BY occurred_at", (task_id,),
    ).fetchall()


class TestResolve:
    """TC-A4-001~004 投递决策"""

    def test_TC_A4_001_direct锁定认领人(self, ds):
        _assign_task(ds, policy="direct", assignee="u1")

        result = resolve_assignment(ds, "T-1", now=_at(0))

        assert result["status"] == "claimed"
        assert result["assignee"] == "u1"
        assert _status(ds, "T-1") == "claimed"
        assert _assignee(ds, "T-1") == "u1"
        assert _events(ds, "T-1") == [("ready", "claimed", "u1")]
        assert _count(ds, "task_worklogs", "task_id = ?", ("T-1",)) == 1

    def test_TC_A4_002_direct缺指派人拒绝(self, ds):
        _assign_task(ds, policy="direct", assignee=None)

        with pytest.raises(AssignmentError):
            resolve_assignment(ds, "T-1")

        assert _status(ds, "T-1") == "ready"
        assert _count(ds, "task_events") == 0

    def test_TC_A4_003_非ready不可投递(self, ds):
        _assign_task(ds, policy="direct", assignee="u1", status="pending")

        with pytest.raises(AssignmentError):
            resolve_assignment(ds, "T-1")

    def test_TC_A4_004_claim投递不锁人(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1", "u2"])

        result = resolve_assignment(ds, "T-1")

        assert result["status"] == "ready"
        assert result["assignee"] is None
        assert _status(ds, "T-1") == "ready"          # 仍等人认领
        assert _assignee(ds, "T-1") is None


class TestClaim:
    """TC-A4-010~014 抢单"""

    def test_TC_A4_010_候选命中认领成功(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1", "u2"])

        result = claim_task(ds, "T-1", "u1", now=_at(0))

        assert result["status"] == "claimed"
        assert _status(ds, "T-1") == "claimed"
        assert _assignee(ds, "T-1") == "u1"
        assert _events(ds, "T-1") == [("ready", "claimed", "u1")]

    def test_TC_A4_011_非候选拒绝(self, ds):
        _assign_task(ds, policy="claim", candidates=["u2"])

        with pytest.raises(AssignmentError):
            claim_task(ds, "T-1", "u1")

        assert _status(ds, "T-1") == "ready"
        assert _count(ds, "task_events") == 0

    def test_TC_A4_012_direct策略不可抢单(self, ds):
        _assign_task(ds, policy="direct", assignee="u1")

        with pytest.raises(AssignmentError):
            claim_task(ds, "T-1", "u1")

    def test_TC_A4_013_并发第二个被拒(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1", "u2"])
        claim_task(ds, "T-1", "u1")

        with pytest.raises(AssignmentError):
            claim_task(ds, "T-1", "u2")

        assert _assignee(ds, "T-1") == "u1"           # 先到者胜
        assert _count(ds, "task_events") == 1

    def test_TC_A4_014_非ready不可认领(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1"], status="in_progress")

        with pytest.raises(AssignmentError):
            claim_task(ds, "T-1", "u1")


class TestReclaim:
    """TC-A4-020~026 claimed→ready（claim_timed_out / 行为表分流）"""

    def test_TC_A4_020_超时回收(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1"], claim_timeout=300)
        claim_task(ds, "T-1", "u1", now=_at(0))

        scanned = scan_claim_timeouts(ds, now=_at(301))

        assert [x["task_id"] for x in scanned["reclaimed"]] == ["T-1"]
        assert scanned["overdue"] == [] and scanned["skipped"] == []
        assert _status(ds, "T-1") == "ready"
        assert _assignee(ds, "T-1") is None           # 清空认领人
        assert ("claimed", "ready", "system") in _events(ds, "T-1")

    def test_TC_A4_021_未超时不动(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1"], claim_timeout=300)
        claim_task(ds, "T-1", "u1", now=_at(0))

        scanned = scan_claim_timeouts(ds, now=_at(1))   # 60s < 300s
        assert scanned["reclaimed"] == [] and scanned["overdue"] == []
        assert _status(ds, "T-1") == "claimed"

    def test_TC_A4_022_等于超时不回收(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1"], claim_timeout=300)
        claim_task(ds, "T-1", "u1", now=_at(0))

        scanned = scan_claim_timeouts(ds, now=_at(5))   # 恰 300s；守卫为严格 >
        assert scanned["reclaimed"] == []
        assert _status(ds, "T-1") == "claimed"

    def test_TC_A4_023_direct只提醒不回收(self, ds):
        _assign_task(ds, policy="direct", assignee="u1", claim_timeout=1)
        resolve_assignment(ds, "T-1", now=_at(0))

        scanned = scan_claim_timeouts(ds, now=_at(9999))
        assert scanned["reclaimed"] == []                 # D25：direct 不回收
        assert [x["task_id"] for x in scanned["overdue"]] == ["T-1"]
        assert _status(ds, "T-1") == "claimed"            # 只提醒，不写库

    def test_TC_A4_024_无认领事件跳过不回退updated_at(self, ds):
        # D26：只认事件账；无 ready→claimed 事件 → skipped，不回退 updated_at
        _assign_task(ds, status="claimed", policy="claim", assignee="u1",
                     candidates=["u1"], claim_timeout=300)
        assert _events(ds, "T-1") == []

        scanned = scan_claim_timeouts(ds, now=_at(301))

        assert scanned["reclaimed"] == []
        assert [(x["task_id"], x["why"]) for x in scanned["skipped"]] == [
            ("T-1", "no_claim_event")]
        assert _status(ds, "T-1") == "claimed"

    def test_TC_A4_025_无事件且无updated_at跳过(self, ds):
        # 时间源缺失 → 跳过（不臆造时间，fail-closed）
        _assign_task(ds, status="claimed", policy="claim", assignee="u1",
                     candidates=["u1"], claim_timeout=300)
        ds.execute("UPDATE tasks SET updated_at = NULL WHERE id = ?", ("T-1",))

        scanned = scan_claim_timeouts(ds, now=_at(9999))
        assert scanned["reclaimed"] == []
        assert scanned["skipped"][0]["why"] == "no_claim_event"
        assert _status(ds, "T-1") == "claimed"

    def test_TC_A4_026_超时列为空走常量兜底(self, ds):
        # D31：claim_timeout_seconds 为 NULL → DEFAULT_CLAIM_TIMEOUT_SECONDS
        _assign_task(ds, policy="claim", candidates=["u1"], claim_timeout=None)
        claim_task(ds, "T-1", "u1", now=_at(0))

        scanned = scan_claim_timeouts(ds, now=_at(301))
        assert [x["task_id"] for x in scanned["reclaimed"]] == ["T-1"]
        assert scanned["reclaimed"][0]["timeout_seconds"] == 300.0


class TestReleaseClaim:
    """TC-A4-040~044 主动释放：仅当前认领人，且策略允许（D29）"""

    def test_release_成功(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1"], claim_timeout=300)
        claim_task(ds, "T-1", "u1", now=_at(0))

        outcome = release_claim(ds, "T-1", "u1", now=_at(1))

        assert outcome["status"] == "ready"
        assert _status(ds, "T-1") == "ready" and _assignee(ds, "T-1") is None
        assert ("claimed", "ready", "u1") in _events(ds, "T-1")

    def test_release_非认领人拒绝(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1", "u2"],
                     claim_timeout=300)
        claim_task(ds, "T-1", "u1", now=_at(0))

        from meta.core.task_assignment import AssignmentPermissionError
        with pytest.raises(AssignmentPermissionError):
            release_claim(ds, "T-1", "u2", now=_at(1))
        assert _status(ds, "T-1") == "claimed"

    def test_release_direct策略拒绝(self, ds):
        _assign_task(ds, policy="direct", assignee="u1")
        resolve_assignment(ds, "T-1", now=_at(0))

        with pytest.raises(AssignmentError):
            release_claim(ds, "T-1", "u1", now=_at(1))

    def test_release_非claimed状态拒绝(self, ds):
        _assign_task(ds, policy="claim", candidates=["u1"])
        with pytest.raises(AssignmentError):
            release_claim(ds, "T-1", "u1", now=_at(1))

    def test_release_空actor拒绝(self, ds):
        from meta.core.task_assignment import AssignmentPermissionError
        with pytest.raises(AssignmentPermissionError):
            release_claim(ds, "T-1", "", now=_at(1))


def test_POLICY_BEHAVIORS_与开启策略一致():
    assert tuple(POLICY_BEHAVIORS) == ENABLED_POLICIES
    assert POLICY_BEHAVIORS["claim"]["reclaim"] is True
    assert POLICY_BEHAVIORS["direct"]["reclaim"] is False
    assert POLICY_BEHAVIORS["direct"]["notify_overdue"] is True


class TestPolicyGate:
    """TC-A4-030~032 未开启策略 fail-closed"""

    @pytest.mark.parametrize("policy", DEFERRED_POLICIES)
    def test_TC_A4_030_三策略关闸(self, ds, policy):
        _assign_task(ds, policy=policy, candidates=["u1"])

        with pytest.raises(AssignmentError):
            resolve_assignment(ds, "T-1")

        assert _status(ds, "T-1") == "ready"

    def test_TC_A4_031_未知策略拒绝(self, ds):
        _assign_task(ds, policy="weird", candidates=["u1"])

        with pytest.raises(AssignmentError):
            resolve_assignment(ds, "T-1")

    def test_TC_A4_032_已开启集合(self):
        assert ENABLED_POLICIES == ("direct", "claim")
        assert DEFAULT_ASSIGN_POLICY == "direct"
        assert "round_robin" in DEFERRED_POLICIES


class TestVisibility:
    """TC-A4-040 候选池反查"""

    def test_TC_A4_040_只返回自己可认领的(self, ds):
        _assign_task(ds, task_id="T-1", policy="claim", candidates=["u1", "u2"])
        _assign_task(ds, task_id="T-2", policy="claim", candidates=["u2"])
        _assign_task(ds, task_id="T-3", policy="direct", assignee="u1")

        mine = list_claimable(ds, "u1")

        assert [x["task_id"] for x in mine] == ["T-1"]
        assert is_candidate({"executor_candidates": ["u9"]}, "u1") is False


class TestRowcountFallback:
    """TC-A4-050~051 驱动不返回 rowcount 时的回读复核（fail-closed）"""

    def test_TC_A4_050_rowcount缺失回读复核成功(self, ds, monkeypatch):
        _assign_task(ds, policy="claim", candidates=["u1"])
        real_execute = ds.execute

        class _NoRowcount:
            def __init__(self, cur):
                self._cur = cur

            def fetchall(self):
                return self._cur.fetchall()

            @property
            def rowcount(self):
                return None

        def wrap(command, params=None):
            cur = real_execute(command, params)
            if command.strip().startswith("UPDATE"):
                return _NoRowcount(cur)   # 模拟驱动不返回 rowcount
            return cur

        monkeypatch.setattr(ds, "execute", wrap, raising=False)

        result = claim_task(ds, "T-1", "u1", now=_at(0))

        assert result["status"] == "claimed"
        assert _status(ds, "T-1") == "claimed"

    def test_TC_A4_051_rowcount缺失且未更新拒绝认领(self, ds, monkeypatch):
        _assign_task(ds, policy="claim", candidates=["u1"])
        real_execute = ds.execute

        class _NoRowcount:
            @property
            def rowcount(self):
                return None

            def fetchall(self):
                return []

        def wrap(command, params=None):
            if command.strip().startswith("UPDATE"):
                return _NoRowcount()      # 模拟更新未生效
            return real_execute(command, params)

        monkeypatch.setattr(ds, "execute", wrap, raising=False)

        with pytest.raises(AssignmentError):
            claim_task(ds, "T-1", "u1", now=_at(0))

        assert _status(ds, "T-1") == "ready"   # fail-closed：不把失败当成功


# ===========================================================================
# 二、任务改派（原 test_task_reassign.py）
#
# M4-1 任务改派（spec §8.2）— 任务域通用能力，审批只是第一消费者
#
# 覆盖:
#   1. 归属双列改写（candidates/assignee）+ 状态不变
#   2. 参与流水留痕（旧 pending→transferred，新 transferred_in/pending）
#   3. 工作日志（entry_type='note'，action=reassign），不伪造 TASK_EVENT
#   4. 准入 fail-closed：非执行人/候选/受托人 → 403；终态 → 409
#   5. 审批附加：waiting_approval + 目标≠提交人 + 目标有 {bo}:approve
#   6. 委托：有效受托人准入期内可改派（归属仍写目标任务列）
# ===========================================================================

from meta.core.task_assignment import (  # noqa: E402
    AssignmentPermissionError,
    TaskNotFoundError,
    reassign_task,
)


def _reassign_task(ds, *, task_id="T-1", type_="story", status="in_progress",
                   assignee="u1", candidates=None, created_by="owner",
                   app_id="wms", doc_ref_type=None):
    cols = ["id", "title", "type", "status", "priority", "app_id",
            "executor_type", "assign_policy", "executor_assignee",
            "executor_candidates", "created_by", "created_at", "updated_at",
            "doc_ref_type"]
    vals = [task_id, "测试任务", type_, status, "normal", app_id,
            "human", "claim", assignee,
            json.dumps(candidates or [], ensure_ascii=False),
            created_by, "2026-11-15T09:00:00", "2026-11-15T09:00:00",
            doc_ref_type]
    ds.execute(
        f"INSERT INTO tasks ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
        tuple(vals),
    )
    return task_id


def _participations(ds, task_id):
    rows = ds.execute(
        "SELECT participant, role, outcome FROM task_participations "
        "WHERE task_id = ? ORDER BY id", (task_id,)).fetchall()
    return {r[0]: {"role": r[1], "outcome": r[2]} for r in rows}


def _task_row(ds, task_id):
    r = ds.execute(
        "SELECT executor_assignee, executor_candidates, status FROM tasks WHERE id = ?",
        (task_id,)).fetchall()[0]
    return {"assignee": r[0], "candidates": _tds.loads_json(r[1] or "[]"), "status": r[2]}


def _worklogs(ds, task_id):
    return ds.execute(
        "SELECT entry_type, actor, summary, detail FROM task_worklogs "
        "WHERE task_id = ? ORDER BY created_at DESC", (task_id,)).fetchall()


class TestReassignOwnership:
    def test_TC_REASSIGN_001_执行人改派改写双列与参与流水(self, ds):
        from meta.core.task_participation import seed_participants

        _reassign_task(ds, task_id="T-1", assignee="u1", candidates=["u1", "u2"])
        with ds.transaction():
            seed_participants(ds, "T-1", ["u1", "u2"], created_by="owner")

        out = reassign_task(ds, "T-1", to_user="u3", actor="u1", reason="休假")

        row = _task_row(ds, "T-1")
        assert row["assignee"] == "u3"
        assert row["candidates"] == ["u3"]          # 真源：候选池 = 新执行人
        assert row["status"] == "in_progress"        # 状态不由改派迁移
        assert out["from_assignee"] == "u1"
        assert out["to_user"] == "u3"

        parts = _participations(ds, "T-1")
        assert parts["u1"]["outcome"] == "transferred"
        assert parts["u2"]["outcome"] == "transferred"   # 其他旧待决行一并转出
        assert parts["u3"]["role"] == "transferred_in"
        assert parts["u3"]["outcome"] == "pending"

    def test_TC_REASSIGN_002_工作日志不伪造事件(self, ds):
        _reassign_task(ds, task_id="T-1", assignee="u1")

        reassign_task(ds, "T-1", to_user="u2", actor="u1", reason="排班调整")

        logs = _worklogs(ds, "T-1")
        assert logs and logs[0][0] == "note"
        assert logs[0][1] == "u1"
        detail = _tds.loads_json(logs[0][3])
        assert detail["action"] == "reassign" and detail["to_user"] == "u2"
        # 改派不是状态迁移：事件账保持 0 条
        count = ds.execute(
            "SELECT COUNT(*) FROM task_events WHERE task_id = ?", ("T-1",)).fetchall()[0][0]
        assert count == 0

    def test_TC_REASSIGN_003_目标已是执行人拒绝(self, ds):
        _reassign_task(ds, task_id="T-1", assignee="u1")

        with pytest.raises(AssignmentError, match="已是当前执行人"):
            reassign_task(ds, "T-1", to_user="u1", actor="u1", reason="x")

    def test_TC_REASSIGN_004_原因必填(self, ds):
        _reassign_task(ds, task_id="T-1", assignee="u1")

        with pytest.raises(AssignmentError, match="原因必填"):
            reassign_task(ds, "T-1", to_user="u2", actor="u1", reason="  ")

    def test_TC_REASSIGN_005_任务不存在(self, ds):
        with pytest.raises(TaskNotFoundError):
            reassign_task(ds, "T-NOPE", to_user="u2", actor="u1", reason="x")


class TestReassignAdmission:
    def test_TC_REASSIGN_010_候选池成员可改派(self, ds):
        _reassign_task(ds, task_id="T-1", assignee="u1", candidates=["u1", "u2"],
                       status="ready")

        out = reassign_task(ds, "T-1", to_user="u5", actor="u2", reason="转派")

        assert out["to_user"] == "u5"
        assert _task_row(ds, "T-1")["assignee"] == "u5"

    def test_TC_REASSIGN_011_无关者fail_closed(self, ds):
        _reassign_task(ds, task_id="T-1", assignee="u1")

        with pytest.raises(AssignmentPermissionError):
            reassign_task(ds, "T-1", to_user="u2", actor="u9", reason="x")

    def test_TC_REASSIGN_012_终态拒绝(self, ds):
        for status in ("done", "failed", "cancelled"):
            _reassign_task(ds, task_id=f"T-{status}", assignee="u1", status=status)
            with pytest.raises(AssignmentError, match="终态"):
                reassign_task(ds, f"T-{status}", to_user="u2", actor="u1",
                              reason="x")

    def test_TC_REASSIGN_013_admin可改派(self, ds):
        _reassign_task(ds, task_id="T-1", assignee="u1")

        reassign_task(ds, "T-1", to_user="u2", actor="root", reason="强制",
                      admin=True)

        assert _task_row(ds, "T-1")["assignee"] == "u2"


class TestReassignApprovalHook:
    def test_TC_REASSIGN_020_审批须waiting_approval(self, ds):
        _reassign_task(ds, task_id="T-A", type_="approval", status="ready",
                       assignee="ap1", created_by="owner",
                       doc_ref_type="purchase_order")

        with pytest.raises(AssignmentError, match="waiting_approval"):
            reassign_task(ds, "T-A", to_user="ap2", actor="ap1", reason="x",
                          target_permitted=True)

    def test_TC_REASSIGN_021_目标不得是提交人(self, ds):
        _reassign_task(ds, task_id="T-A", type_="approval", status="waiting_approval",
                       assignee="ap1", created_by="submitter",
                       doc_ref_type="purchase_order")

        with pytest.raises(AssignmentError, match="提交人"):
            reassign_task(ds, "T-A", to_user="submitter", actor="ap1",
                          reason="x", target_permitted=True)

    def test_TC_REASSIGN_022_目标无审批权限fail_closed(self, ds):
        _reassign_task(ds, task_id="T-A", type_="approval", status="waiting_approval",
                       assignee="ap1", created_by="submitter",
                       doc_ref_type="purchase_order")

        with pytest.raises(AssignmentPermissionError, match="审批权限"):
            reassign_task(ds, "T-A", to_user="ap2", actor="ap1",
                          reason="x", target_permitted=False)

    def test_TC_REASSIGN_023_审批改派成功(self, ds):
        _reassign_task(ds, task_id="T-A", type_="approval", status="waiting_approval",
                       assignee="ap1", created_by="submitter",
                       doc_ref_type="purchase_order")

        out = reassign_task(ds, "T-A", to_user="ap2", actor="ap1", reason="换人",
                            target_permitted=True)

        assert out["to_user"] == "ap2"
        assert _task_row(ds, "T-A")["assignee"] == "ap2"


class TestReassignViaDelegation:
    def test_TC_REASSIGN_030_有效受托人可改派(self, ds):
        from meta.core.task_delegation import create_delegation

        _reassign_task(ds, task_id="T-1", assignee="u1", app_id="wms")
        create_delegation(ds, delegator="u1", delegate="u9",
                          scope_type="app", scope_value="wms")

        out = reassign_task(ds, "T-1", to_user="u2", actor="u9", reason="委托人休假")

        assert out["to_user"] == "u2"

    def test_TC_REASSIGN_031_范围不匹配不授权(self, ds):
        from meta.core.task_delegation import create_delegation

        _reassign_task(ds, task_id="T-1", assignee="u1", app_id="wms")
        create_delegation(ds, delegator="u1", delegate="u9",
                          scope_type="app", scope_value="tms")

        with pytest.raises(AssignmentPermissionError):
            reassign_task(ds, "T-1", to_user="u2", actor="u9", reason="x")

    def test_TC_REASSIGN_032_过期委托不授权(self, ds):
        from meta.core.task_delegation import create_delegation

        _reassign_task(ds, task_id="T-1", assignee="u1", app_id="wms")
        create_delegation(ds, delegator="u1", delegate="u9", scope_type="any",
                          effective_from="2026-01-01T00:00:00",
                          effective_to="2026-02-01T00:00:00")

        with pytest.raises(AssignmentPermissionError):
            reassign_task(ds, "T-1", to_user="u2", actor="u9", reason="x")


# ===========================================================================
# 三、委托（原 test_task_delegation.py）
#
# M4-3 委托（spec §8.4）— 准入期身份展开，不改归属
#
# 覆盖:
#   1. 委托 CRUD：创建 / 列表 / active / 调整 / 撤销（撤销 = status='revoked'）
#   2. 配置校验：自委托 / 缺 delegate / 范围缺值 / 非法范围 / 区间倒置 / 区间重叠 → 400
#   3. 权限：非 admin 不能代配、不能改他人配置（403）；admin 可代配；不存在 404；未登录 401
#   4. 有效期命中 → 可代投票且记 decided_by / on_behalf_of
#   5. 有效期外 / 已撤销 / 范围不符 → 409（非参与人）
#   6. 委托给任务提交人（created_by）→ 409（四眼）
#   7. 委托人自己仍可投（不受委托影响）
#   8. 收件箱可见性：受托人在「todo」分区看到任务
#   9. scope_type='type' 对非审批任务生效
# ===========================================================================

from meta.services.task_participation import (  # noqa: E402
    ParticipationConflictError,
    decide_with_participation,
)

NOW = "2026-11-15T09:00:00"


@pytest.fixture()
def registry():
    from meta.core.bo_action_registry import bo_action_registry

    saved = dict(bo_action_registry._actions)
    bo_action_registry.clear()
    yield bo_action_registry
    bo_action_registry._actions.clear()
    bo_action_registry._actions.update(saved)


def _register(registry, action_id, handler):
    registry.register(action_id, handler, description="M4-3 测试 action",
                      object_type="*", category="business",
                      input_schema={"type": "object", "properties": {}})


def _ok_handler(new_status="approved", calls=None):
    def _h(payload, context):
        if calls is not None:
            calls.append(context)
        return {"success": True,
                "data": {"new_status": new_status, "doc_ref": "DOC-1"}}

    return _h


def _deleg_task(ds, *, task_id="T-1", type_="approval", status="waiting_approval",
                mode="any", participants=None, created_by="u-sub", app_id="wms",
                with_actions=True):
    config = {"completion_mode": mode}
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
            None, json.dumps(candidates, ensure_ascii=False),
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


def _parts(ds, task_id="T-1"):
    from meta.core.task_participation import list_participations
    return {r["participant"]: r for r in list_participations(ds, task_id)}


def _admin():
    return {"user_id": "admin", "permissions": ["*"]}


def _user(uid):
    return {"user_id": uid, "permissions": []}


class TestDelegationCrud:
    """TC-DELEG-001~003 CRUD 与权限"""

    def test_TC_DELEG_001_生命周期(self, ds):
        from meta.api.task_delegation_api import (
            active_delegations_service, create_delegation_service,
            list_delegations_service, revoke_delegation_service,
            update_delegation_service,
        )

        payload, code = create_delegation_service(
            user=_user("u1"),
            body={"delegate": "u9", "scope_type": "any", "reason": "出差"},
            data_source=ds)
        assert code == 200
        delegation_id = payload["data"]["id"]
        assert payload["data"]["delegator"] == "u1"
        assert payload["data"]["status"] == "active"

        payload, code = list_delegations_service(user=_user("u1"), data_source=ds)
        assert code == 200 and payload["data"]["total"] == 1

        payload, code = active_delegations_service(user=_user("u9"), data_source=ds)
        assert code == 200 and [r["delegator"] for r in payload["data"]["items"]] == ["u1"]

        payload, code = update_delegation_service(
            delegation_id, user=_user("u1"),
            body={"effective_to": "2026-12-31T00:00:00", "reason": "改期"},
            data_source=ds)
        assert code == 200 and payload["data"]["effective_to"].startswith("2026-12-31")

        payload, code = revoke_delegation_service(
            delegation_id, user=_user("u1"), data_source=ds)
        assert code == 200 and payload["data"]["status"] == "revoked"

        payload, _ = active_delegations_service(user=_user("u9"), data_source=ds)
        assert payload["data"]["items"] == []                     # 撤销即失效
        payload, _ = list_delegations_service(
            user=_user("u1"), include_inactive=True, data_source=ds)
        assert payload["data"]["total"] == 1                      # 审计保留

    def test_TC_DELEG_002_配置校验400(self, ds):
        from meta.api.task_delegation_api import create_delegation_service

        cases = [
            {"delegate": "u1"},                                   # 自委托
            {},                                                   # 缺 delegate
            {"delegate": "u9", "scope_type": "app"},              # 范围缺值
            {"delegate": "u9", "scope_type": "weird", "scope_value": "x"},
            {"delegate": "u9", "effective_from": "2026-11-16T00:00:00",
             "effective_to": "2026-11-15T00:00:00"},              # 区间倒置
        ]
        for body in cases:
            _, code = create_delegation_service(
                user=_user("u1"), body=body, data_source=ds)
            assert code == 400, body

        create_delegation_service(
            user=_user("u1"),
            body={"delegate": "u9", "effective_from": "2026-11-15T00:00:00",
                  "effective_to": "2026-11-20T00:00:00"},
            data_source=ds)
        _, code = create_delegation_service(                   # 区间重叠
            user=_user("u1"),
            body={"delegate": "u9", "effective_from": "2026-11-18T00:00:00",
                  "effective_to": "2026-11-25T00:00:00"},
            data_source=ds)
        assert code == 400

    def test_TC_DELEG_003_权限边界(self, ds):
        from meta.api.task_delegation_api import (
            create_delegation_service, list_delegations_service,
            revoke_delegation_service, update_delegation_service,
        )

        _, code = create_delegation_service(
            user=_user("u2"), body={"delegator": "u1", "delegate": "u9"},
            data_source=ds)
        assert code == 403                                     # 非 admin 不能代配
        _, code = create_delegation_service(
            user=_admin(), body={"delegator": "u1", "delegate": "u9"},
            data_source=ds)
        assert code == 200                                     # admin 可代配
        row = list_delegations_service(user=_user("u1"), data_source=ds)[0]["data"]["items"][0]
        assert row["created_by"] == "admin"

        payload, _ = list_delegations_service(user=_user("u2"), data_source=ds)
        assert payload["data"]["items"] == []                   # 非 admin 只看自己

        _, code = update_delegation_service(
            row["id"], user=_user("u2"), body={"reason": "x"}, data_source=ds)
        assert code == 403
        _, code = revoke_delegation_service(
            row["id"], user=_user("u2"), data_source=ds)
        assert code == 403
        _, code = revoke_delegation_service(99999, user=_admin(), data_source=ds)
        assert code == 404

        _, code = create_delegation_service(
            user=None, body={"delegate": "u9"}, data_source=ds)
        assert code == 401


class TestDelegatedDecision:
    """TC-DELEG-004~009 决策准入展开"""

    def _delegate(self, ds, **kwargs):
        from meta.core.task_delegation import create_delegation
        with ds.transaction():
            return create_delegation(ds, delegator="u1", delegate="u9", **kwargs)

    def test_TC_DELEG_004_有效期命中可代投且留痕(self, ds, registry):
        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _deleg_task(ds, participants=["u1", "u2"], mode="all")
        self._delegate(ds, scope_type="any",
                       effective_from="2026-11-15T09:00:00",
                       effective_to="2026-11-15T18:00:00")

        out = decide_with_participation(
            ds, "T-1", decision="approve", actor="u9",
            reviewer_permission=True, now="2026-11-15T10:00:00")

        assert out["status"] == "partially_approved"
        row = _parts(ds)["u1"]
        assert row["outcome"] == "accepted"
        assert row["decided_by"] == "u9"
        assert row["on_behalf_of"] == "u1"

    def test_TC_DELEG_005_有效期外与撤销后409(self, ds, registry):
        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _deleg_task(ds, participants=["u1", "u2"], mode="all")
        row = self._delegate(ds, scope_type="any",
                             effective_from="2026-11-15T09:00:00",
                             effective_to="2026-11-15T10:00:00")

        with pytest.raises(ParticipationConflictError):       # 区间外
            decide_with_participation(
                ds, "T-1", decision="approve", actor="u9",
                reviewer_permission=True, now="2026-11-15T11:00:00")

        from meta.core.task_delegation import revoke_delegation
        with ds.transaction():
            revoke_delegation(ds, row["id"], now="2026-11-15T09:30:00")
        with pytest.raises(ParticipationConflictError):       # 已撤销
            decide_with_participation(
                ds, "T-1", decision="approve", actor="u9",
                reviewer_permission=True, now="2026-11-15T09:45:00")

    def test_TC_DELEG_006_范围不符409(self, ds, registry):
        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _deleg_task(ds, type_="story", status="in_progress", mode="all",
                    participants=["u1", "u2"], with_actions=False)
        self._delegate(ds, scope_type="type", scope_value="approval")

        with pytest.raises(ParticipationConflictError):
            decide_with_participation(
                ds, "T-1", decision="approve", actor="u9", now=NOW)

        # 范围命中（type=story）⇒ 非审批任务同样可代处理
        with ds.transaction():
            from meta.core.task_delegation import update_delegation
            for item in __import__("meta.core.task_delegation", fromlist=["list_delegations"]).list_delegations(ds, delegator="u1"):
                update_delegation(ds, item["id"], status="revoked")
        from meta.core.task_delegation import create_delegation
        with ds.transaction():
            create_delegation(ds, delegator="u1", delegate="u9",
                              scope_type="type", scope_value="story", now=NOW)

        out = decide_with_participation(
            ds, "T-1", decision="approve", actor="u9", now=NOW)
        assert out["status"] == "partially_approved"
        assert out["remaining"] == ["u2"]
        assert _parts(ds)["u1"]["on_behalf_of"] == "u1"

    def test_TC_DELEG_007_受托人是提交人409四眼(self, ds):
        _deleg_task(ds, participants=["u1"], created_by="u9")
        self._delegate(ds, scope_type="any")

        with pytest.raises(ParticipationConflictError):
            decide_with_participation(
                ds, "T-1", decision="approve", actor="u9",
                reviewer_permission=True, now=NOW)

    def test_TC_DELEG_008_委托人自己仍可投(self, ds, registry):
        _register(registry, "demo.approve", _ok_handler())
        _register(registry, "demo.reject", _ok_handler("rejected"))
        _deleg_task(ds, participants=["u1", "u2"], mode="all")
        self._delegate(ds, scope_type="any")

        out = decide_with_participation(
            ds, "T-1", decision="approve", actor="u1",
            reviewer_permission=True, now=NOW)

        assert out["status"] == "partially_approved"
        row = _parts(ds)["u1"]
        assert row["decided_by"] == "u1"
        assert row["on_behalf_of"] is None

    def test_TC_DELEG_009_受托人收件箱可见(self, ds):
        from meta.core.task_inbox import inbox_query

        _deleg_task(ds, type_="story", status="in_progress",
                    participants=["u1", "u2"], with_actions=False)
        self._delegate(ds, scope_type="any")

        result = inbox_query(ds, actor="u9")
        assert [e["task_id"] for e in result["entries"]] == ["T-1"]
        assert "todo" in result["entries"][0]["buckets"]