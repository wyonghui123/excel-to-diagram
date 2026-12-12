# -*- coding: utf-8 -*-
"""[T3 2026-11-19] 统一交付生命周期 — 派生 / 迁移校验 / 适用里程碑单测。

覆盖 spec `docs/specs/spec-delivery-t3-lifecycle-2026-11-19/spec.md` §3.5：
派生（最小链 / 跳跃 / 终态优先）、开关关闭、ASN/POD 开关、internal 双侧过账、
advance_rule 三档、迁移合法/非法/flow 外/终态迁出、配置非法、适用里程碑。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.delivery.lifecycle import (
    ADVANCE_RULES,
    DEFAULT_FLOW,
    DLV_CONFIG_INVALID,
    DLV_INVALID_TRANSITION,
    DLV_MILESTONE_NOT_IN_FLOW,
    DeliveryStateError,
    DeliveryTypeConfig,
    applicable_milestones,
    assert_transition,
    derive_status,
    gray_mismatch_counts,
    gray_scan,
    is_terminal,
    lint_config,
    milestone_order,
    milestone_reached,
    reset_gray_counts,
)


def _cfg(flow="", **kwargs):
    return DeliveryTypeConfig(milestone_flow=tuple(flow.split("→")) if flow else (),
                              **kwargs)


# ─────────────────────────────────────────────────────────────────────────────
# 元数据单一来源
# ─────────────────────────────────────────────────────────────────────────────

def test_milestone_order_comes_from_yaml():
    assert milestone_order() == ("draft", "released", "shipped",
                                 "arrived", "posted", "closed")


def test_default_flow_is_minimal_chain():
    assert DEFAULT_FLOW == ("arrived", "posted")


# ─────────────────────────────────────────────────────────────────────────────
# 派生：基础 / 跳跃 / 终态
# ─────────────────────────────────────────────────────────────────────────────

def test_derive_empty_delivery_is_draft():
    assert derive_status({"direction": "outbound"}) == "draft"


def test_derive_minimal_chain_arrived_then_posted():
    row = {"direction": "outbound", "arrived_at": "2026-11-19 10:00:00"}
    assert derive_status(row) == "arrived"

    row["posted_out_at"] = "2026-11-19 11:00:00"
    assert derive_status(row) == "posted"


def test_derive_allows_jump():
    row = {"direction": "inbound", "arrived_at": "2026-11-19 10:00:00"}
    assert derive_status(row, _cfg("arrived→posted")) == "arrived"


def test_derive_terminal_precedence():
    row = {"direction": "outbound",
           "arrived_at": "2026-11-19 10:00:00",
           "posted_out_at": "2026-11-19 11:00:00",
           "reversed_at": "2026-11-19 12:00:00"}
    assert derive_status(row) == "reversed"

    row.pop("reversed_at")
    row["cancelled_at"] = "2026-11-19 12:30:00"
    assert derive_status(row) == "cancelled"


def test_derive_ignores_milestone_not_in_flow():
    """flow 未启用 shipped：shipped_at 存在也不出 shipped。"""
    row = {"direction": "outbound", "shipped_at": "2026-11-19 09:00:00"}
    assert derive_status(row, _cfg("arrived→posted")) == "draft"


def test_derive_closed_only_when_in_flow():
    row = {"direction": "outbound",
           "arrived_at": "2026-11-19 10:00:00",
           "posted_out_at": "2026-11-19 11:00:00",
           "closed_at": "2026-11-19 12:00:00"}
    assert derive_status(row) == "posted"
    assert derive_status(row, _cfg("arrived→posted→closed")) == "closed"


# ─────────────────────────────────────────────────────────────────────────────
# 派生：开关
# ─────────────────────────────────────────────────────────────────────────────

def test_asn_required_blocks_shipped():
    row = {"direction": "outbound", "shipped_at": "2026-11-19 09:00:00"}
    cfg = _cfg("shipped→arrived", asn_required=True)

    assert derive_status(row, cfg) == "draft"
    row["asn_no"] = "ASN-001"
    assert derive_status(row, cfg) == "shipped"


def test_pod_required_blocks_arrived():
    row = {"direction": "outbound", "arrived_at": "2026-11-19 10:00:00"}
    cfg = _cfg("arrived→posted", pod_required=True)

    assert derive_status(row, cfg) == "draft"
    row["pod_received_at"] = "2026-11-19 10:05:00"
    assert derive_status(row, cfg) == "arrived"


def test_internal_posted_requires_both_sides():
    row = {"direction": "internal", "arrived_at": "2026-11-19 10:00:00",
           "posted_out_at": "2026-11-19 11:00:00"}
    assert derive_status(row) == "arrived"

    row["posted_in_at"] = "2026-11-19 12:00:00"
    assert derive_status(row) == "posted"


# ─────────────────────────────────────────────────────────────────────────────
# 数量门槛：advance_rule 三档
# ─────────────────────────────────────────────────────────────────────────────

def _lines(*pairs):
    return [{"planned_qty": planned, "shipped_qty": shipped}
            for planned, shipped in pairs]


def test_advance_rule_all_lines_requires_every_line():
    row = {"direction": "outbound", "shipped_at": "2026-11-19 09:00:00"}
    lines = _lines((10, 10), (5, 2))
    cfg = _cfg("shipped→arrived")

    assert derive_status(row, cfg, lines) == "draft"
    assert not milestone_reached(row, "shipped", cfg, lines)


def test_advance_rule_any_line_needs_one_line():
    row = {"direction": "outbound", "shipped_at": "2026-11-19 09:00:00"}
    lines = _lines((10, 10), (5, 2))
    cfg = _cfg("shipped→arrived", advance_rule="any_line")

    assert derive_status(row, cfg, lines) == "shipped"


def test_advance_rule_first_event_skips_quantity():
    row = {"direction": "outbound", "shipped_at": "2026-11-19 09:00:00"}
    lines = _lines((10, 0))
    cfg = _cfg("shipped→arrived", advance_rule="first_event")

    assert derive_status(row, cfg, lines) == "shipped"


def test_advance_rule_ignores_cancelled_and_zero_plan_lines():
    row = {"direction": "outbound", "shipped_at": "2026-11-19 09:00:00"}
    lines = [
        {"planned_qty": 10, "shipped_qty": 10},
        {"planned_qty": 5, "shipped_qty": 0, "cancelled_at": "2026-11-19 08:00:00"},
        {"planned_qty": 0, "shipped_qty": 0},
    ]
    cfg = _cfg("shipped→arrived")
    assert derive_status(row, cfg, lines) == "shipped"


# ─────────────────────────────────────────────────────────────────────────────
# 迁移校验
# ─────────────────────────────────────────────────────────────────────────────

def test_assert_transition_returns_action():
    assert assert_transition("draft", "released", _cfg("released→arrived")) == "release"
    assert assert_transition("arrived", "posted") == "confirm_posted"
    assert assert_transition("posted", "closed",
                             _cfg("arrived→posted→closed")) == "close"
    assert assert_transition("shipped", "reversed") == "reverse"


def test_assert_transition_rejects_unknown_pair():
    with pytest.raises(DeliveryStateError) as exc:
        assert_transition("draft", "posted")
    assert exc.value.code == DLV_INVALID_TRANSITION


def test_assert_transition_rejects_regression_pair():
    """posted→arrived 不在迁移表中（回退只能走红字单）。"""
    with pytest.raises(DeliveryStateError) as exc:
        assert_transition("posted", "arrived")
    assert exc.value.code == DLV_INVALID_TRANSITION


def test_assert_transition_rejects_milestone_out_of_flow():
    with pytest.raises(DeliveryStateError) as exc:
        assert_transition("arrived", "closed", _cfg("arrived→posted"))
    assert exc.value.code == DLV_MILESTONE_NOT_IN_FLOW


def test_assert_transition_rejects_terminal_exit():
    assert is_terminal("cancelled") and is_terminal("reversed")
    with pytest.raises(DeliveryStateError) as exc:
        assert_transition("cancelled", "draft")
    assert exc.value.code == DLV_INVALID_TRANSITION


# ─────────────────────────────────────────────────────────────────────────────
# 配置归一 / 适用里程碑
# ─────────────────────────────────────────────────────────────────────────────

def test_config_from_row_parses_flow_and_switches():
    cfg = DeliveryTypeConfig.from_row({
        "milestone_flow": "released→shipped→arrived",
        "asn_required": 1,
        "pod_required": 0,
        "rejection_enabled": 0,
        "carrier_required": 1,
        "putaway_required": 0,
    })
    assert cfg.milestone_flow == ("released", "shipped", "arrived")
    assert cfg.asn_required is True and cfg.carrier_required is True
    assert cfg.pod_required is False
    assert cfg.advance_rule == "all_lines"


def test_config_rejects_unknown_milestone():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({"milestone_flow": "released→foo"})
    assert exc.value.code == DLV_CONFIG_INVALID


def test_config_rejects_unknown_advance_rule():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({"advance_rule": "some_lines"})
    assert exc.value.code == DLV_CONFIG_INVALID
    assert ADVANCE_RULES == ("all_lines", "any_line", "first_event")


def test_applicable_milestones_default_and_custom():
    assert applicable_milestones() == ("draft", "arrived", "posted")
    assert applicable_milestones(_cfg("released→shipped→arrived")) == (
        "draft", "released", "shipped", "arrived")


# ─────────────────────────────────────────────────────────────────────────────
# 配置 lint L1–L7（T5）
# ─────────────────────────────────────────────────────────────────────────────

def test_lint_l1_rejects_unordered_flow():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({"milestone_flow": "shipped→released→arrived"})
    assert exc.value.code == DLV_CONFIG_INVALID
    assert "L1" in str(exc.value)


def test_lint_l2_requires_arrived_or_posted():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({"milestone_flow": "released→shipped"})
    assert exc.value.code == DLV_CONFIG_INVALID
    assert "L2" in str(exc.value)


def test_lint_l3_asn_requires_shipped():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({
            "milestone_flow": "arrived→posted", "asn_required": 1})
    assert exc.value.code == DLV_CONFIG_INVALID
    assert "L3" in str(exc.value)


def test_lint_l4_pod_requires_arrived():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({
            "milestone_flow": "posted", "pod_required": 1})
    assert exc.value.code == DLV_CONFIG_INVALID
    assert "L4" in str(exc.value)


def test_lint_l5_putaway_requires_posted():
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row({
            "milestone_flow": "released→shipped→arrived", "putaway_required": 1})
    assert exc.value.code == DLV_CONFIG_INVALID
    assert "L5" in str(exc.value)


def test_lint_l6_rejection_outbound_is_warning_only():
    cfg = DeliveryTypeConfig(milestone_flow=("arrived", "posted"),
                             rejection_enabled=True)
    warnings = lint_config(cfg, direction="outbound")
    assert len(warnings) == 1 and "L6" in warnings[0]
    assert lint_config(cfg, direction="inbound") == []


def test_lint_valid_config_passes():
    cfg = DeliveryTypeConfig.from_row({
        "milestone_flow": "released→shipped→arrived→posted→closed",
        "asn_required": 1, "pod_required": 1, "putaway_required": 1,
        "rejection_enabled": 1, "carrier_required": 1,
    })
    assert cfg.milestone_flow[-1] == "closed"
    assert lint_config(cfg, direction="inbound") == []


# ─────────────────────────────────────────────────────────────────────────────
# 灰度比对（T8）
# ─────────────────────────────────────────────────────────────────────────────

class _GrayDS:
    """只实现 gray_scan 所需查询（deliveries / delivery_lines / 类型配置）。"""

    def __init__(self, rows, lines=None):
        self._rows = rows
        self._lines = lines or []

    def query(self, sql, params=None):
        if "FROM deliveries" in sql:
            return list(self._rows)
        if "FROM delivery_lines" in sql:
            return list(self._lines)
        # type_definitions / PRAGMA：按配置缺失处理（走 doc_type 兜底）
        return []


def test_gray_scan_counts_stored_vs_derived_mismatch():
    reset_gray_counts()
    rows = [
        {"id": 1, "doc_type": "sales_delivery", "direction": "outbound",
         "shipped_at": "2026-11-19 09:00:00", "status": "draft"},
        {"id": 2, "doc_type": "sales_delivery", "direction": "outbound",
         "shipped_at": "2026-11-19 09:00:00", "status": "shipped"},
    ]
    result = gray_scan(_GrayDS(rows))

    assert result["scanned"] == 2
    assert result["mismatches"] == 1
    assert result["counts"] == {"sales_delivery": 1}
    assert gray_mismatch_counts() == {"sales_delivery": 1}
    reset_gray_counts()


def test_gray_scan_respects_advance_rule_with_lines():
    """数量门槛未达成时派生值停在 draft，与落库值一致，不计分歧。"""
    reset_gray_counts()
    rows = [{"id": 1, "doc_type": "sales_delivery", "direction": "outbound",
             "shipped_at": "2026-11-19 09:00:00", "status": "draft"}]
    lines = [{"delivery_id": 1, "planned_qty": 10, "shipped_qty": 2}]
    result = gray_scan(_GrayDS(rows, lines))

    assert result["mismatches"] == 0
    assert gray_mismatch_counts() == {}
    reset_gray_counts()

