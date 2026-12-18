from meta.tests import test_db_support as _tds
# -*- coding: utf-8 -*-
"""任务生命周期：统一状态机 + 阶段推进 + 队列配置（A2 / M5-3 / S2）。

合并自 test_task_state_machine / test_task_stage_advance / test_task_queue_manager。
三者均为 unit 标记；stage/queue 两组 ds fixture 按来源前缀改名隔离，
且部分用例直接建 tasks / task_queues / task_slas 表。

ALLOW_RAW_SQL: 测试替身直接建 task_* 表并写 raw SQL；仅豁免本文件。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402

pytestmark = pytest.mark.unit


# ===========================================================================
# 一、统一任务状态机（原 test_task_state_machine.py）
#
# 测试 meta.core.task_state_machine 模块（A2：11 态迁移表 + 迁移守卫）
#
# 覆盖目标（对齐 §12.1 Phase 0 验收「全量迁移表有单测覆盖」）：
#   1. 迁移表与 §7.2 spec 一致（18 条 + §9.13.4.2-3 取消出边 4 条 = 22 条）
#   2. 11×11 全量组合：声明外的迁移一律拒绝
#   3. 终态无出边（dead 除外，可人工重放）
#   4. 每个守卫的通过 / 拒绝 / 缺上下文 fail-closed
# ===========================================================================

from meta.core.task_state_machine import (  # noqa: E402
    GUARDS,
    TASK_ACTION_MAP,
    TASK_ACTIONS,
    TERMINAL_STATES,
    TASK_STATES,
    TRANSITION_TABLE,
    TaskTransitionError,
    TransitionContext,
    allowed_transitions,
    applicable_actions,
    assert_transition,
    can_transition,
    evaluate_transition,
    is_terminal,
    require_transition,
    validate_state,
)

# §7.2 mermaid 派生的期望迁移集合（测试侧独立声明，用于与模块实现互校）
EXPECTED_TRANSITIONS = {
    ("pending", "ready"),
    ("pending", "cancelled"),
    ("ready", "claimed"),
    ("ready", "skipped"),
    ("claimed", "in_progress"),
    ("claimed", "ready"),
    ("in_progress", "waiting_approval"),
    ("waiting_approval", "in_progress"),
    ("waiting_approval", "done"),
    ("waiting_approval", "failed"),
    ("in_progress", "blocked"),
    ("blocked", "in_progress"),
    ("in_progress", "done"),
    ("in_progress", "failed"),
    ("in_progress", "cancelled"),
    ("failed", "ready"),
    ("failed", "dead"),
    ("dead", "ready"),
    # §9.13.4.2 第 3 条：cancel 允许的来源状态补齐（pending/in_progress 已有）
    ("ready", "cancelled"),
    ("claimed", "cancelled"),
    ("failed", "cancelled"),
    ("waiting_approval", "cancelled"),
}

EXPECTED_STATES = {
    "pending", "ready", "claimed", "in_progress", "blocked",
    "waiting_approval", "done", "failed", "cancelled", "skipped", "dead",
}


def ctx_for_guard(guard_name):
    """为某守卫构造最小「可通过」上下文（也顺带证明守卫无多余依赖）。"""
    mapping = {
        None: TransitionContext(),
        "deps_satisfied": TransitionContext(deps_satisfied=True),
        "claimable": TransitionContext(actor_in_candidates=True),
        "edge_condition_failed": TransitionContext(edge_condition_satisfied=False),
        "claim_timed_out": TransitionContext(claim_elapsed_seconds=400,
                                             claim_timeout_seconds=300),
        "reviewer_configured": TransitionContext(reviewer_configured=True),
        "review_permission": TransitionContext(actor_has_review_permission=True),
        "approve_authorized": TransitionContext(
            actor_has_review_permission=True, requires_four_eyes=True,
            actor="bob", submitter_id="alice"),
        "acceptance_passed": TransitionContext(acceptance_passed=True),
        "retry_available": TransitionContext(retry_exhausted=False),
        "retry_exhausted": TransitionContext(retry_exhausted=True),
    }
    return mapping[guard_name]


class TestTransitionTable:
    """迁移表与 §7.2 spec 一致性"""

    def test_state_set_matches_spec(self):
        """TC-TSM-001: 状态全集为 11 态"""
        assert TASK_STATES == EXPECTED_STATES
        assert len(TASK_STATES) == 11

    def test_transition_table_matches_spec(self):
        """TC-TSM-002: 迁移表恰为 spec 派生的 22 条（18 + 取消补齐 4）"""
        actual = {(r.from_state, r.to_state) for r in TRANSITION_TABLE}
        assert actual == EXPECTED_TRANSITIONS
        assert len(actual) == 22

    def test_no_duplicate_rule(self):
        """TC-TSM-003: 同一 (from,to) 不重复声明"""
        pairs = [(r.from_state, r.to_state) for r in TRANSITION_TABLE]
        assert len(pairs) == len(set(pairs))

    def test_terminal_states(self):
        """TC-TSM-004: 终态 = done/cancelled/skipped"""
        assert TERMINAL_STATES == {"done", "cancelled", "skipped"}

    def test_every_non_terminal_state_has_out_edge(self):
        """TC-TSM-005: 每个非终态至少有一条出边（dead 亦非终态）"""
        for state in TASK_STATES - TERMINAL_STATES:
            assert allowed_transitions(state), f"{state} 无出边"

    def test_terminal_states_have_no_out_edge(self):
        """TC-TSM-006: 终态无出边"""
        for state in TERMINAL_STATES:
            assert allowed_transitions(state) == frozenset()
            assert is_terminal(state) is True

    def test_dead_is_not_terminal(self):
        """TC-TSM-007: dead 可人工重放（dead → ready），不是终态"""
        assert is_terminal("dead") is False
        assert allowed_transitions("dead") == {"ready"}


class TestStructuralValidation:
    """结构校验：声明内放行、声明外拒绝"""

    def test_all_declared_transitions_allowed(self):
        """TC-TSM-010: 全部声明迁移结构上可通过"""
        for frm, to in EXPECTED_TRANSITIONS:
            assert can_transition(frm, to) is True, f"{frm}→{to} 应放行"
            assert assert_transition(frm, to).to_state == to

    def test_all_undeclared_combinations_rejected(self):
        """TC-TSM-011: 11×11 全量组合中，声明外的一律拒绝"""
        for frm in TASK_STATES:
            for to in TASK_STATES:
                expected = (frm, to) in EXPECTED_TRANSITIONS
                assert can_transition(frm, to) is expected, f"{frm}→{to}"

    def test_assert_transition_raises_on_illegal(self):
        """TC-TSM-012: 非法迁移抛 TaskTransitionError"""
        with pytest.raises(TaskTransitionError) as exc:
            assert_transition("pending", "done")
        assert "非法迁移" in str(exc.value)

    def test_assert_transition_raises_from_terminal(self):
        """TC-TSM-013: 终态出发的迁移一律拒绝"""
        for state in TERMINAL_STATES:
            with pytest.raises(TaskTransitionError):
                assert_transition(state, "ready")

    def test_unknown_state_rejected(self):
        """TC-TSM-014: 未知状态名一律拒绝"""
        for bad in ("", "PENDING", "completed", "started"):
            with pytest.raises(TaskTransitionError):
                validate_state(bad)
            with pytest.raises(TaskTransitionError):
                can_transition(bad, "ready")
            with pytest.raises(TaskTransitionError):
                is_terminal(bad)

    def test_allowed_transitions_returns_frozenset(self):
        """TC-TSM-015: 出边集合为 frozenset"""
        assert isinstance(allowed_transitions("in_progress"), frozenset)
        assert allowed_transitions("in_progress") == {
            "waiting_approval", "blocked", "done", "failed", "cancelled"}


class TestGuards:
    """守卫：通过 / 拒绝 / fail-closed"""

    def test_every_rule_guard_is_registered(self):
        """TC-TSM-020: 迁移表引用的守卫均已注册"""
        for rule in TRANSITION_TABLE:
            for name in rule.guards:
                assert name in GUARDS, f"未注册守卫: {name}"

    def test_every_guard_passes_with_satisfying_ctx(self):
        """TC-TSM-021: 每个守卫在满足上下文时放行"""
        for name, fn in GUARDS.items():
            result = fn(ctx_for_guard(name))
            assert result.ok is True, f"守卫 {name} 应放行：{result.reason}"

    def test_missing_context_fails_closed(self):
        """TC-TSM-022: 缺上下文一律拒绝（fail-closed）"""
        for name, fn in GUARDS.items():
            result = fn(TransitionContext())
            assert result.ok is False, f"守卫 {name} 缺上下文应拒绝"
            assert result.reason

    def test_deps_not_satisfied_rejected(self):
        """TC-TSM-023: 依赖未满足不能 ready"""
        ctx = TransitionContext(deps_satisfied=False)
        assert evaluate_transition("pending", "ready", ctx).ok is False

    def test_claimable_by_candidates_or_policy(self):
        """TC-TSM-024: 候选池命中或分配策略命中，二者其一即可认领"""
        assert evaluate_transition(
            "ready", "claimed", TransitionContext(actor_in_candidates=True)).ok is True
        assert evaluate_transition(
            "ready", "claimed", TransitionContext(assign_policy_hit=True)).ok is True
        assert evaluate_transition("ready", "claimed", TransitionContext(
            actor_in_candidates=False, assign_policy_hit=False)).ok is False

    def test_claim_timeout_recycle(self):
        """TC-TSM-025: claim 超时才可回收"""
        assert evaluate_transition("claimed", "ready", TransitionContext(
            claim_elapsed_seconds=301, claim_timeout_seconds=300)).ok is True
        assert evaluate_transition("claimed", "ready", TransitionContext(
            claim_elapsed_seconds=300, claim_timeout_seconds=300)).ok is False

    def test_edge_condition_failed_skips(self):
        """TC-TSM-026: edge 条件不满足才可 skipped"""
        assert evaluate_transition("ready", "skipped", TransitionContext(
            edge_condition_satisfied=False)).ok is True
        assert evaluate_transition("ready", "skipped", TransitionContext(
            edge_condition_satisfied=True)).ok is False

    def test_acceptance_gate(self):
        """TC-TSM-027: 验收未通过不能 done"""
        assert evaluate_transition("in_progress", "done", TransitionContext(
            acceptance_passed=True)).ok is True
        r = evaluate_transition("in_progress", "done", TransitionContext(
            acceptance_passed=False))
        assert r.ok is False and "验收" in r.reason

    def test_retry_boundary(self):
        """TC-TSM-028: retry 未超限 → ready；超限 → dead"""
        assert evaluate_transition("failed", "ready", TransitionContext(
            retry_exhausted=False)).ok is True
        assert evaluate_transition("failed", "ready", TransitionContext(
            retry_exhausted=True)).ok is False
        assert evaluate_transition("failed", "dead", TransitionContext(
            retry_exhausted=True)).ok is True
        assert evaluate_transition("failed", "dead", TransitionContext(
            retry_exhausted=False)).ok is False

    def test_reviewer_required_to_enter_approval(self):
        """TC-TSM-029: 未配置审核人不能进 waiting_approval"""
        assert evaluate_transition("in_progress", "waiting_approval",
                                   TransitionContext(reviewer_configured=True)).ok is True
        assert evaluate_transition("in_progress", "waiting_approval",
                                   TransitionContext(reviewer_configured=False)).ok is False

    def test_review_permission_gate(self):
        """TC-TSM-030: 无审核权限不能流转 waiting_approval 出边"""
        for to in ("in_progress", "failed"):
            assert evaluate_transition("waiting_approval", to, TransitionContext(
                actor_has_review_permission=False)).ok is False
            assert evaluate_transition("waiting_approval", to, TransitionContext(
                actor_has_review_permission=True)).ok is True

    def test_four_eyes_maker_checker(self):
        """TC-TSM-031: type=approval 审核通过须四眼（审核人 ≠ 提交人）"""
        base = dict(actor_has_review_permission=True, requires_four_eyes=True,
                    submitter_id="alice")
        assert evaluate_transition("waiting_approval", "done",
                                   TransitionContext(actor="bob", **base)).ok is True
        r = evaluate_transition("waiting_approval", "done",
                                TransitionContext(actor="alice", **base))
        assert r.ok is False and "四眼" in r.reason

    def test_four_eyes_not_required_allows_self(self):
        """TC-TSM-032: 非 approval 任务不强制四眼"""
        assert evaluate_transition("waiting_approval", "done", TransitionContext(
            actor_has_review_permission=True, requires_four_eyes=False,
            actor="alice", submitter_id="alice")).ok is True

    def test_unguarded_transition_needs_no_context(self):
        """TC-TSM-033: 无守卫迁移（如 blocked→in_progress）无需上下文"""
        assert evaluate_transition("blocked", "in_progress").ok is True
        assert evaluate_transition("claimed", "in_progress").ok is True
        assert evaluate_transition("dead", "ready").ok is True
        assert evaluate_transition("pending", "cancelled").ok is True


class TestEvaluateAndRequire:
    """综合判定入口"""

    def test_every_declared_transition_passes_with_ctx(self):
        """TC-TSM-040: 每条声明迁移在满足上下文的场景下均可通过"""
        for rule in TRANSITION_TABLE:
            ctx = ctx_for_guard(rule.guard)
            result = evaluate_transition(rule.from_state, rule.to_state, ctx)
            assert result.ok is True, \
                f"{rule.from_state}→{rule.to_state}（守卫 {rule.guard}）：{result.reason}"

    def test_evaluate_returns_false_for_illegal(self):
        """TC-TSM-041: 非法迁移返回 ok=False（不抛异常）"""
        result = evaluate_transition("done", "ready", TransitionContext())
        assert result.ok is False
        assert "非法迁移" in result.reason

    def test_evaluate_missing_ctx_for_guarded(self):
        """TC-TSM-042: 有守卫但未传上下文 → 拒绝"""
        result = evaluate_transition("pending", "ready")
        assert result.ok is False
        assert "guard context missing" in result.reason

    def test_require_transition_raises_on_guard_fail(self):
        """TC-TSM-043: require_transition 守卫不过时抛错"""
        with pytest.raises(TaskTransitionError) as exc:
            require_transition("pending", "ready",
                               TransitionContext(deps_satisfied=False))
        assert "迁移被拒" in str(exc.value)

    def test_require_transition_returns_rule_on_success(self):
        """TC-TSM-044: require_transition 通过时返回规则"""
        rule = require_transition("pending", "ready",
                                  TransitionContext(deps_satisfied=True))
        assert rule.from_state == "pending"
        assert rule.to_state == "ready"
        assert rule.guard == "deps_satisfied"

    def test_full_happy_path_closed_loop(self):
        """TC-TSM-045: 一条主链 pending→…→done 全链可通过"""
        steps = [
            ("pending", "ready", TransitionContext(deps_satisfied=True)),
            ("ready", "claimed", TransitionContext(actor_in_candidates=True)),
            ("claimed", "in_progress", TransitionContext()),
            ("in_progress", "waiting_approval", TransitionContext(reviewer_configured=True)),
            ("waiting_approval", "done", TransitionContext(
                actor_has_review_permission=True, requires_four_eyes=True,
                actor="bob", submitter_id="alice")),
        ]
        for frm, to, ctx in steps:
            require_transition(frm, to, ctx)
        assert is_terminal("done") is True


class TestTaskActions:
    """TC-TSM-050~ 动作目录（spec §9.13.4.2 / D-AP-17）"""

    def test_action_declarations_are_consistent(self):
        """TC-TSM-050: 动作名唯一、可抵达状态合法、索引与元组一致"""
        names = [a.action for a in TASK_ACTIONS]
        assert len(names) == len(set(names))
        assert TASK_ACTION_MAP.keys() == set(names)
        for decl in TASK_ACTIONS:
            if decl.to_state:
                validate_state(decl.to_state)
            for state in decl.allowed_from:
                validate_state(state)

    def test_ready_state_offers_claim_and_start(self):
        """TC-TSM-051: ready → 认领 + 启动 + 取消（hold 已上线 / delegate 未上线）"""
        acts = {a.action for a in applicable_actions("ready", "story")}
        assert "claim" in acts
        assert "start" in acts
        assert "cancel" in acts       # §9.13.6 第 2 步已上线
        assert "hold" in acts
        assert "delegate" not in acts  # available=False，未上线不暴露

    def test_approval_waiting_offers_decision_only_for_approval(self):
        """TC-TSM-052: 审批动作按任务类型过滤（故事任务不出决策按钮）"""
        approval = {a.action for a in applicable_actions("waiting_approval", "approval")}
        story = {a.action for a in applicable_actions("waiting_approval", "story")}
        assert "decision" in approval and "participate" in approval
        assert "withdraw" in approval      # §9.13.6 第 3 步已上线
        assert "decision" not in story
        assert "withdraw" not in story

    def test_terminal_state_has_no_actions(self):
        """TC-TSM-053: 终态无任何动作"""
        for state in ("done", "cancelled", "skipped"):
            assert applicable_actions(state, "approval") == ()

    def test_unavailable_actions_can_be_listed(self):
        """TC-TSM-054: 声明但端点未上线的动作默认隐去，显式要求时可见"""
        default = {a.action for a in applicable_actions("ready", "story")}
        full = {a.action for a in applicable_actions(
            "ready", "story", include_unavailable=True)}
        assert "delegate" not in default
        assert "delegate" in full
        assert "release" not in full   # claimed 专用（allowed_from 先于 available 过滤）


class TestYamlDeclaration:
    """[R1 2026-11-21] task.yaml 为状态机唯一事实源（spec §5.7 第一步）"""

    def _yaml(self):
        import yaml
        from pathlib import Path

        path = Path(__file__).resolve().parents[3] / "schemas" / "task.yaml"
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    def test_states_and_transitions_declared_in_yaml(self):
        """TC-TSM-060: YAML states/迁移边与 spec 期望集合一致（代码由其派生）"""
        data = self._yaml()
        states = {s["code"]: s.get("category", "normal") for s in data["states"]}
        assert set(states) == TASK_STATES == EXPECTED_STATES
        assert {c for c, cat in states.items() if cat == "terminal"} == TERMINAL_STATES

        rules = [r for r in data["rules"] if r["type"] == "state_transition"]
        assert len(rules) == len({r["id"] for r in rules}) == len(EXPECTED_TRANSITIONS)
        edges = {(from_state, r["to_state"])
                 for r in rules for from_state in r["from_states"]}
        assert edges == EXPECTED_TRANSITIONS

    def test_guard_names_declared_in_yaml(self):
        """TC-TSM-061: 守卫名经顶层 guards 声明（有序），与代码守卫表一致"""
        data = self._yaml()
        declared = {}
        for rule in data["rules"]:
            if rule["type"] != "state_transition":
                continue
            guards = tuple(rule.get("guards") or ())
            # 不得回到 semantics.custom.guard 的第二份名单
            custom = (rule.get("semantics") or {}).get("custom") or {}
            assert "guard" not in custom, rule["id"]
            for from_state in rule["from_states"]:
                declared[(from_state, rule["to_state"])] = guards
        actual = {(r.from_state, r.to_state): r.guards for r in TRANSITION_TABLE}
        assert actual == declared
        for guards in declared.values():
            for guard in guards:
                assert guard in GUARDS


# [R1 2026-11-21] 改动前（commit 2bf86e45 之前）代码内 TRANSITION_TABLE 的守卫
# 名单基线：用于逐条证明「YAML guards 声明 == 原代码映射」，值与顺序均已写死。
LEGACY_EDGE_GUARDS = {
    ("pending", "ready"): ("deps_satisfied",),
    ("pending", "cancelled"): (),
    ("ready", "claimed"): ("claimable",),
    ("ready", "skipped"): ("edge_condition_failed",),
    ("ready", "cancelled"): (),
    ("claimed", "in_progress"): (),
    ("claimed", "ready"): ("claim_timed_out",),
    ("claimed", "cancelled"): (),
    ("in_progress", "waiting_approval"): ("reviewer_configured",),
    ("waiting_approval", "in_progress"): ("review_permission",),
    ("waiting_approval", "done"): ("approve_authorized",),
    ("waiting_approval", "failed"): ("review_permission",),
    ("waiting_approval", "cancelled"): (),
    ("in_progress", "blocked"): (),
    ("blocked", "in_progress"): (),
    ("in_progress", "done"): ("acceptance_passed",),
    ("in_progress", "failed"): (),
    ("in_progress", "cancelled"): (),
    ("failed", "ready"): ("retry_available",),
    ("failed", "dead"): ("retry_exhausted",),
    ("failed", "cancelled"): (),
    ("dead", "ready"): (),
}


class TestGuardDeclaration:
    """[R1 2026-11-21] spec §5.7 第 2 步：守卫名单声明化后的等价性/失败语义"""

    def test_guard_sequence_matches_legacy_code_baseline(self):
        """TC-TSM-070: 22 条边的守卫名序列与原代码映射逐条等价（含顺序）"""
        actual = {
            (rule.from_state, rule.to_state): tuple(rule.guards)
            for rule in TRANSITION_TABLE
        }
        assert actual == LEGACY_EDGE_GUARDS

    def test_guard_names_resolve_to_callables_at_build(self):
        """TC-TSM-071: 构建期已把守卫名解析为 callable，数量与声明一致"""
        from meta.core.task_state_machine import _TRANSITION_GUARDS

        for rule in TRANSITION_TABLE:
            fns = _TRANSITION_GUARDS[(rule.from_state, rule.to_state)]
            assert len(fns) == len(rule.guards)
            assert all(callable(fn) for fn in fns)
            for name, fn in zip(rule.guards, fns):
                assert fn is GUARDS[name]

    def test_unknown_guard_name_fails_transition_table_build(self):
        """TC-TSM-072: YAML 声明了未实现的守卫名 → 构建迁移表即报错（fail-closed）"""
        from types import SimpleNamespace

        from meta.core import task_state_machine as tsm

        bad_rule = SimpleNamespace(
            rule_type=tsm.RuleType.STATE_TRANSITION,
            from_states=["ready"], to_state="claimed", name="坏守卫",
            guards=["no_such_guard"], description="")
        with pytest.raises(RuntimeError) as exc:
            tsm._build_transition_table(SimpleNamespace(rules=[bad_rule]))
        assert "no_such_guard" in str(exc.value)

    def test_edge_without_guards_behaves_as_before(self):
        """TC-TSM-073: 无 guards 字段的边 = 无守卫，行为与原实现一致"""
        rule = {(r.from_state, r.to_state): r for r in TRANSITION_TABLE}[
            ("blocked", "in_progress")]
        assert rule.guards == ()
        assert rule.guard is None
        assert evaluate_transition("blocked", "in_progress").ok is True
        assert require_transition("blocked", "in_progress") is rule

    def test_guard_failure_messages_unchanged(self):
        """TC-TSM-074: 守卫拒绝的错误码前缀 / 文案逐字不变"""
        result = evaluate_transition(
            "in_progress", "done", TransitionContext(acceptance_passed=False))
        assert result.ok is False
        assert result.reason == "验收未通过（checklist / eval 阈值）"

        with pytest.raises(TaskTransitionError) as exc:
            require_transition("in_progress", "done",
                               TransitionContext(acceptance_passed=False))
        assert str(exc.value) == (
            "迁移被拒: in_progress → done：验收未通过（checklist / eval 阈值）")

        assert evaluate_transition("pending", "ready").reason == (
            "guard context missing: deps_satisfied")


class TestGuardFieldParsing:
    """yaml_loader 对 guards 字段的形态校验（不 import 服务层）"""

    def _parse(self, value):
        from meta.core.yaml_loader import parse_state_transition_guards

        return parse_state_transition_guards(
            {"id": "task_demo", "guards": value})

    def test_absent_guards_means_no_guard(self):
        """TC-TSM-080: 缺省 / 空数组 = 无守卫"""
        assert self._parse(None) == []
        assert self._parse([]) == []

    def test_guards_preserve_order(self):
        """TC-TSM-081: 守卫顺序原样保留（执行顺序由声明决定）"""
        assert self._parse(["a", "b"]) == ["a", "b"]

    def test_guards_must_be_list(self):
        """TC-TSM-082: 非数组形态报错"""
        with pytest.raises(ValueError):
            self._parse("deps_satisfied")
        with pytest.raises(ValueError):
            self._parse({"guard": "deps_satisfied"})

    def test_guards_reject_empty_or_non_string(self):
        """TC-TSM-083: 空串 / 空白 / 非字符串报错"""
        for bad in ([""], ["  "], [None], [1], ["ok", ""]):
            with pytest.raises(ValueError):
                self._parse(bad)

    def test_guards_reject_duplicates(self):
        """TC-TSM-084: 同一条边重复声明同一守卫报错"""
        with pytest.raises(ValueError):
            self._parse(["deps_satisfied", "deps_satisfied"])


# ===========================================================================
# 二、阶段推进（原 test_task_stage_advance.py）
#
# 覆盖：两阶段推进（stage_no / 候选人 / 参与流水 / SLA 重开）、末阶段回落
# 原有完成语义、重复推进幂等（SLA 不重复开单）。
# ===========================================================================

from meta.core.task_participation import seed_participants  # noqa: E402
from meta.core.task_sla import open_sla  # noqa: E402
from meta.services.task_participation import decide_with_participation  # noqa: E402
from meta.services.task_stage import advance_stage, next_stage  # noqa: E402

T0 = datetime(2026, 11, 15, 9, 0, 0)


def _prepare_stage_schema(source):
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_participation import ensure_participation_tables
    from meta.core.task_schema import ensure_task_tables
    from meta.core.task_sla import ensure_sla_tables

    ensure_task_tables(source)
    ensure_task_event_tables(source)
    ensure_sla_tables(source)
    ensure_participation_tables(source)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _stage_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_lifecycle_stage_tpl", _prepare_stage_schema)


@pytest.fixture()
def stage_ds(tmp_path, _stage_db_template):
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(_stage_db_template, tmp_path / 'stage.db')


def _snapshot(stages):
    return {'policy_code': 'PO_TWO_STAGE', 'task_type': 'approval',
            'steps': [{'step_no': 1, 'stage_no': stage, 'approver_type': 'user',
                       'approver_ref': ref, 'approve_mode': 'any',
                       'action_type': 'approve', 'routing_json': None,
                       'sla_hours': hours, 'min_amount': None,
                       'max_amount': None}
                      for stage, ref, hours in stages]}


def _seed_task(stage_ds, snapshot, *, candidates=('alice',), stage_no=1,
               task_type='work_order', sla_hours=None):
    ts = T0.isoformat(timespec='seconds')
    stage_ds.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, priority, '
        'executor_candidates, executor_config, inputs, doc_ref_type, doc_ref_id, '
        'created_by, stage_no, created_at, updated_at, attempt) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ['T-1', '两阶段任务', task_type, 'waiting_approval', 'human', 'P2',
         json.dumps(list(candidates)),
         json.dumps({'completion_mode': 'any'}), json.dumps(
             {'policy_snapshot': snapshot}),
         'transfer_order', '1', 'alice', stage_no, ts, ts, 0])
    seed_participants(stage_ds, 'T-1', list(candidates), role='required',
                      created_by='alice')
    if sla_hours:
        open_sla(stage_ds, task_id='T-1', sla_key='resolution', name='首阶段',
                 target_seconds=sla_hours * 3600, start_at=T0)
    return 'T-1'


def test_next_stage():
    snapshot = _snapshot([(1, 'alice', None), (2, 'bob', None),
                          (3, 'carol', None)])
    assert next_stage(snapshot, 1) == 2
    assert next_stage(snapshot, 3) is None
    assert next_stage({}, 1) is None


def test_advance_moves_to_next_stage(stage_ds):
    snapshot = _snapshot([(1, 'alice', 24), (2, 'bob', 48)])
    _seed_task(stage_ds, snapshot, sla_hours=24)

    result = decide_with_participation(stage_ds, 'T-1', decision='approve',
                                       actor='alice', now=T0)

    assert result['status'] == 'stage_advanced'
    assert result['stage_no'] == 2
    assert result['candidates'] == ['bob']

    row = stage_ds.query('SELECT stage_no, executor_candidates, executor_config '
                         'FROM tasks WHERE id = ?', ['T-1'])[0]
    assert row['stage_no'] == 2
    assert _tds.loads_json(row['executor_candidates']) == ['bob']
    assert _tds.loads_json(row['executor_config'])['stage'] == 2

    pending = stage_ds.query("SELECT participant FROM task_participations "
                             "WHERE task_id = ? AND outcome = 'pending'", ['T-1'])
    assert [r['participant'] for r in pending] == ['bob']

    slas = stage_ds.query('SELECT sla_key, stage FROM task_slas WHERE task_id = ? '
                          'ORDER BY created_at', ['T-1'])
    keys = {r['sla_key']: r['stage'] for r in slas}
    assert keys['stage-2'] == 'in_progress'
    assert keys['resolution'] == 'cancelled'


def test_advance_is_idempotent_for_sla(stage_ds):
    snapshot = _snapshot([(1, 'alice', 24), (2, 'bob', 48)])
    _seed_task(stage_ds, snapshot)
    assert decide_with_participation(stage_ds, 'T-1', decision='approve',
                                     actor='alice', now=T0)['status'] == \
        'stage_advanced'
    reloaded = stage_ds.query('SELECT * FROM tasks WHERE id = ?', ['T-1'])[0]
    assert advance_stage(stage_ds, reloaded, actor='bob', now=T0) is None
    rows = stage_ds.query("SELECT id FROM task_slas WHERE task_id = ? "
                          "AND sla_key = 'stage-2'", ['T-1'])
    assert len(rows) == 1


def test_last_stage_completes_normally(stage_ds):
    snapshot = _snapshot([(1, 'alice', None), (2, 'bob', None)])
    _seed_task(stage_ds, snapshot)
    decide_with_participation(stage_ds, 'T-1', decision='approve', actor='alice',
                              now=T0)
    result = decide_with_participation(stage_ds, 'T-1', decision='approve',
                                       actor='bob', now=T0)
    assert result['status'] == 'completed'
    row = stage_ds.query('SELECT stage_no FROM tasks WHERE id = ?', ['T-1'])[0]
    assert row['stage_no'] == 2


def test_empty_next_stage_pool_keeps_stage_with_reason(stage_ds):
    snapshot = _snapshot([(1, 'alice', None),
                          (2, None, None)])  # 第二阶段无取人来源
    _seed_task(stage_ds, snapshot)
    result = decide_with_participation(stage_ds, 'T-1', decision='approve',
                                       actor='alice', now=T0)
    assert result['status'] == 'stage_advanced'
    assert result['candidates'] == []
    assert result['assign_reason'] == 'no_member'


def _multi_snapshot(steps):
    """steps = [(step_no, stage_no, ref, hours, approve_mode)]"""
    return {'policy_code': 'PO_MULTI_STAGE', 'task_type': 'approval',
            'steps': [{'step_no': step_no, 'stage_no': stage_no,
                       'approver_type': 'user', 'approver_ref': ref,
                       'approve_mode': mode, 'action_type': 'approve',
                       'routing_json': None, 'sla_hours': hours,
                       'min_amount': None, 'max_amount': None}
                      for step_no, stage_no, ref, hours, mode in steps]}


def test_stage_sla_uses_min_hours_across_steps(stage_ds):
    """阶段 SLA = 同阶段各步 sla_hours 最小值（spec §9.4 阶段聚合）。"""
    snapshot = _multi_snapshot([
        (1, 1, 'alice', None, 'any'),
        (2, 2, 'bob', 48, 'any'),
        (3, 2, 'carol', 12, 'any'),
    ])
    _seed_task(stage_ds, snapshot)

    result = advance_stage(stage_ds, stage_ds.query(
        'SELECT * FROM tasks WHERE id = ?', ['T-1'])[0], actor='alice', now=T0)

    assert result['status'] == 'stage_advanced'
    sla = stage_ds.query("SELECT target_seconds, due_at FROM task_slas "
                         "WHERE task_id = ? AND sla_key = 'stage-2'", ['T-1'])[0]
    assert sla['target_seconds'] == 12 * 3600
    assert str(sla['due_at']).replace(' ', 'T') == '2026-11-15T21:00:00'


def test_stage_completion_mode_all_if_any_step_all(stage_ds):
    """阶段会签口径：任一步 all ⇒ 整阶段 all。"""
    snapshot = _multi_snapshot([
        (1, 1, 'alice', None, 'any'),
        (2, 2, 'bob', None, 'any'),
        (3, 2, 'carol', None, 'all'),
    ])
    _seed_task(stage_ds, snapshot)

    advance_stage(stage_ds, stage_ds.query(
        'SELECT * FROM tasks WHERE id = ?', ['T-1'])[0], actor='alice', now=T0)

    row = stage_ds.query('SELECT executor_config FROM tasks WHERE id = ?',
                         ['T-1'])[0]
    assert _tds.loads_json(row['executor_config'])['completion_mode'] == 'all'


def test_advance_cas_skips_when_stage_moved(stage_ds, monkeypatch):
    """CAS：取人期间阶段已被并发推进 ⇒ 放弃本次 UPDATE（返回 None）。"""
    snapshot = _multi_snapshot([
        (1, 1, 'alice', None, 'any'),
        (2, 2, 'bob', None, 'any'),
        (3, 3, 'carol', None, 'any'),
    ])
    _seed_task(stage_ds, snapshot)
    loaded = stage_ds.query('SELECT * FROM tasks WHERE id = ?', ['T-1'])[0]

    def _resolve_after_concurrent_move(snapshot_arg, stage_arg, ctx):
        stage_ds.execute('UPDATE tasks SET stage_no = 2 WHERE id = ?', ['T-1'])
        return {'action': 'approve', 'candidates': ['bob'], 'notify': [],
                'explain': [], 'reason': None, 'source': '', 'ctx': ctx}

    monkeypatch.setattr('meta.services.task_stage.resolve_stage',
                        _resolve_after_concurrent_move)

    assert advance_stage(stage_ds, loaded, actor='alice', now=T0) is None
    row = stage_ds.query('SELECT stage_no FROM tasks WHERE id = ?', ['T-1'])[0]
    assert row['stage_no'] == 2     # 未被二次推进到 3


# ===========================================================================
# 三、队列配置（原 test_task_queue_manager.py）
#
# TaskQueueManager 队列配置单源 / 同名去重测试（task-two-generation S2）
#
# 覆盖目标：
#   1. 同 config 连续 register_queue 两次 → 同名 executor 只有 1 个（旧池被 shutdown）
#   2. 临时 SQLite 建 task_queues 并插入 5 行 → load_queues_from_db 后 get_queue_stats 显示 5 队列
# ===========================================================================

from meta.core.task_queue_manager import TaskQueueManager, QueueConfig  # noqa: E402
from meta.core.task_infra_schema import ensure_task_infra_tables  # noqa: E402

SEED_QUEUES = (
    ('critical', 10, 2, 600),
    ('ai_high', 20, 3, 1200),
    ('ai_normal', 30, 5, 1800),
    ('business', 50, 3, 300),
    ('background', 100, 2, 600),
)


def _prepare_queue_schema(source):
    ensure_task_infra_tables(source)


@pytest.fixture(scope="module")
def _queue_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "task_lifecycle_queue_tpl", _prepare_queue_schema)


@pytest.fixture()
def queue_ds(tmp_path, _queue_db_template):
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(_queue_db_template, tmp_path / "queues.db")


def test_register_queue_duplicate_no_executor_leak():
    """同名队列重复注册：executor 被替换且旧池关闭，不新增条目。"""
    manager = TaskQueueManager()
    config = QueueConfig(name='business', priority=50, max_workers=3, timeout=300, enabled=True)

    manager.register_queue(config)
    first_executor = manager._executors['business']

    manager.register_queue(config)

    assert len(manager._executors) == 1
    assert len(manager._queues) == 1
    assert manager._executors['business'] is not first_executor
    # 旧线程池已被 shutdown（_shutdown 为 True）
    assert first_executor._shutdown is True

    manager.shutdown()


def test_load_queues_from_db_registers_five_queues(queue_ds):
    """DB 播种 5 行 → load_queues_from_db 后 get_queue_stats 有 5 个队列。"""
    for name, priority, max_workers, timeout in SEED_QUEUES:
        queue_ds.execute(
            "INSERT INTO task_queues (name, priority, max_workers, timeout, enabled) "
            "VALUES (?, ?, ?, ?, 1)",
            (name, priority, max_workers, timeout),
        )

    manager = TaskQueueManager(queue_ds)
    manager.load_queues_from_db()

    stats = manager.get_queue_stats()
    assert len(stats) == 5
    assert {s['name'] for s in stats} == {row[0] for row in SEED_QUEUES}
    assert len(manager._executors) == 5

    manager.shutdown()