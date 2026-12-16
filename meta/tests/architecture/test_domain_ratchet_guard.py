# -*- coding: utf-8 -*-
"""[B18 2026-12-16] platform_check ERROR 分域棘轮守卫（只降不升）。"""
from meta.tools import domain_ratchet as dr


def test_classify_domain_is_deterministic():
    assert dr.classify_domain("sales_order") == "sales"
    assert dr.classify_domain("purchase_order_service") == "procurement"
    assert dr.classify_domain("work_order_closure_service") == "manufacturing"
    assert dr.classify_domain("inventory_reservation") == "inventory"
    assert dr.classify_domain("fulfillment_order_service") == "inventory"
    assert dr.classify_domain("attendance_leave_service") == "hcm"
    assert dr.classify_domain("retail_return_service") == "retail"
    assert dr.classify_domain("customer_invoice_service") == "sales"
    assert dr.classify_domain("payment_voucher_service") == "finance"
    assert dr.classify_domain("<platform>") == "platform"
    assert dr.classify_domain("unknown_widget_service") == "other"
    assert dr.classify_domain("") == "other"
    assert dr.classify_domain(None) == "other"


def test_build_counts_filters_warn_and_groups_by_domain():
    issues = [
        {"level": "ERROR", "mechanism": "table_const", "bo": "sales_order"},
        {"level": "ERROR", "mechanism": "table_const", "bo": "sales_order_line"},
        {"level": "ERROR", "mechanism": "raw_sql", "bo": "attendance_service"},
        {"level": "WARN", "mechanism": "raw_sql", "bo": "sales_order"},
    ]
    counts = dr.build_counts(issues)
    assert counts["total"] == 3
    assert counts["domains"] == {
        "hcm": {"raw_sql": 1},
        "sales": {"table_const": 2},
    }
    assert counts["mechanisms"] == {"raw_sql": 1, "table_const": 2}


def test_ratchet_violations_detects_any_increase_but_allows_drop():
    baseline = {
        "domains": {"sales": {"table_const": 2}, "hcm": {"raw_sql": 1}},
        "mechanisms": {"table_const": 2, "raw_sql": 1},
        "total": 3,
    }
    assert dr.ratchet_violations(baseline, baseline) == []

    lowered = {
        "domains": {"sales": {"table_const": 1}},
        "mechanisms": {"table_const": 1},
        "total": 1,
    }
    assert dr.ratchet_violations(lowered, baseline) == []

    increased = {
        "domains": {"sales": {"table_const": 3}},
        "mechanisms": {"table_const": 3},
        "total": 3,
    }
    problems = dr.ratchet_violations(increased, baseline)
    assert any("域 sales 机制 table_const 计数上涨" in item for item in problems)
    assert any("机制 table_const 计数上涨" in item for item in problems)

    new_domain = {
        "domains": {"retail": {"raw_sql": 1}},
        "mechanisms": {"raw_sql": 1},
        "total": 1,
    }
    problems = dr.ratchet_violations(new_domain, baseline)
    assert any("域 retail 机制 raw_sql 计数上涨" in item for item in problems)

    total_up = {"domains": {}, "mechanisms": {}, "total": 4}
    problems = dr.ratchet_violations(total_up, baseline)
    assert any("ERROR 总数上涨" in item for item in problems)


def test_domain_ratchet_baseline_structural_integrity():
    baseline = dr.load_baseline()
    assert baseline["version"] == 1
    assert isinstance(baseline["domains"], dict)
    assert isinstance(baseline["mechanisms"], dict)
    assert baseline["total"] == sum(baseline["mechanisms"].values())
    domain_total = sum(
        count for items in baseline["domains"].values()
        for count in items.values())
    assert baseline["total"] == domain_total
    assert set(baseline["domains"]).issubset(set(dr.DOMAINS))
    for domain, items in baseline["domains"].items():
        assert isinstance(items, dict), domain
        for mechanism, count in items.items():
            assert isinstance(mechanism, str) and mechanism
            assert isinstance(count, int) and count > 0
    for mechanism, count in baseline["mechanisms"].items():
        assert isinstance(count, int) and count > 0
    assert baseline["mechanisms"].get("table_const", 0) > 0
    assert baseline["mechanisms"].get("raw_sql", 0) > 0
    assert baseline["mechanisms"].get("raw_write", 0) > 0
    assert baseline["total"] > 0
