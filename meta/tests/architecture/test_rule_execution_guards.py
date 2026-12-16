# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: B18 绕过负例仅构造源码字符串喂给 AST 扫描器，不执行任何 SQL。
"""[B18 2026-12-16] 规则执行闭环守卫：矩阵一致 + 主域清零 + 绕过负例 + 豁免棘轮。"""
from datetime import date

from meta.tools import rule_execution_matrix as rem

OK_KINDS = {
    "state_transition": {
        "consumers": [{"module": "x.py", "symbol": "apply_state"}],
        "tests": ["test_x.py"],
        "consumer_ok": True,
        "test_ok": True,
    },
    "deletion": {
        "consumers": [{"module": "x.py", "symbol": "DeletionService"}],
        "tests": ["test_x.py"],
        "consumer_ok": True,
        "test_ok": True,
    },
    "numbering": {
        "consumers": [{"module": "x.py", "symbol": "resolve_document_numbering"}],
        "tests": ["test_x.py"],
        "consumer_ok": True,
        "test_ok": True,
    },
}

SYNTHETIC_DOCS = [
    ("sales_order.yaml", {
        "id": "sales_order",
        "table_name": "sales_orders",
        "rules": [{"id": "confirm", "type": "state_transition"}],
        "deletion_policy": {"id": "delete_sales_order"},
        "document": {"numbering": {"id": "so_no"}},
    }),
]


def _payload(docs=None, bypasses=None, exemptions=None, kind_details=None):
    return rem.build_payload(
        docs=docs if docs is not None else SYNTHETIC_DOCS,
        bypasses=bypasses if bypasses is not None else [],
        exemptions=exemptions if exemptions is not None else {
            "ratchet": {"initial_total": 0}, "exemptions": {}},
        kind_details=kind_details or OK_KINDS,
    )


def test_rule_execution_matrix_in_sync_and_exit_conditions():
    problems, payload = rem.check_matrix()
    assert problems == [], problems
    summary = payload["summary"]
    assert summary["total"] > 0
    assert summary["main_domain_declared_only"] == 0
    assert summary["main_domain_bypassable"] == 0
    assert summary["status"]["untested"] == 0
    assert summary["status"]["declared_only"] == summary["exempt"]

    declared = [r for r in payload["rules"]
                if r["status"] == rem.STATUS_DECLARED_ONLY]
    assert declared, "应为 disabled 遗留规则保留 declared_only 豁免样本"
    for rule in declared:
        assert rule["object_id"] not in rem.MAIN_DOMAIN_OBJECTS
        assert "exempt" in rule

    for kind, detail in payload["kinds"].items():
        assert detail["consumer_ok"], kind
        assert detail["test_ok"], kind

    main_objects = set(rem.MAIN_DOMAIN_OBJECTS)
    for entry in payload["bypasses"]:
        assert entry["type"] != rem.BYPASS_SEQUENCE_WRITE, entry
        assert not (main_objects & set(entry["object_ids"])), entry


def test_compute_rule_status_four_states():
    assert rem.compute_rule_status(
        enabled=False, consumer_ok=True, test_ok=True,
        has_bypass=False) == rem.STATUS_DECLARED_ONLY
    assert rem.compute_rule_status(
        enabled=True, consumer_ok=False, test_ok=True,
        has_bypass=False) == rem.STATUS_DECLARED_ONLY
    assert rem.compute_rule_status(
        enabled=True, consumer_ok=True, test_ok=True,
        has_bypass=True) == rem.STATUS_BYPASSABLE
    assert rem.compute_rule_status(
        enabled=True, consumer_ok=True, test_ok=False,
        has_bypass=False) == rem.STATUS_UNTESTED
    assert rem.compute_rule_status(
        enabled=True, consumer_ok=True, test_ok=True,
        has_bypass=False) == rem.STATUS_ENFORCED


def test_scanner_catches_naked_status_delete_and_sequence_write():
    table_map = {"sales_orders": ["sales_order"]}
    source = '''
def run(ds):
    ds.execute("UPDATE sales_orders SET status = 'cancelled' WHERE id = ?", [1])
    ds.execute("DELETE FROM sales_orders WHERE id = ?", [2])
    ds.execute("INSERT INTO number_sequences (code) VALUES (?)", ['SO'])
'''
    evidence = rem.scan_sources(
        {"meta/services/demo_service.py": source}, table_map)
    by_type = {item["type"]: item for item in evidence}
    assert set(by_type) == {
        rem.BYPASS_STATUS_WRITE,
        rem.BYPASS_DIRECT_DELETE,
        rem.BYPASS_SEQUENCE_WRITE,
    }
    status_entry = by_type[rem.BYPASS_STATUS_WRITE]
    assert status_entry["table"] == "sales_orders"
    assert status_entry["object_ids"] == ["sales_order"]
    assert status_entry["affected_kinds"] == [
        "state_transition", "state_field_policy"]
    assert by_type[rem.BYPASS_DIRECT_DELETE]["affected_kinds"] == ["deletion"]
    assert by_type[rem.BYPASS_SEQUENCE_WRITE]["affected_kinds"] == ["numbering"]


def test_scanner_ignores_non_bypass_and_unified_sequence_point():
    table_map = {"sales_orders": ["sales_order"]}
    source = '''
def run(ds):
    ds.execute("UPDATE sales_orders SET updated_at = ? WHERE id = ?", [1, 2])
    ds.execute("SELECT * FROM number_sequences WHERE code = ?", ['SO'])
'''
    evidence = rem.scan_sources(
        {"meta/services/normal_service.py": source}, table_map)
    assert evidence == []

    sequence_source = '''
def next_no(ds):
    ds.execute("UPDATE number_sequences SET current_value = current_value + 1 WHERE id = ?", [1])
'''
    evidence = rem.scan_sources(
        {"meta/services/document_number_service.py": sequence_source}, table_map)
    assert evidence == []
    evidence = rem.scan_sources(
        {"meta/services/rogue_service.py": sequence_source}, table_map)
    assert [item["type"] for item in evidence] == [rem.BYPASS_SEQUENCE_WRITE]


def test_main_domain_bypass_is_detected_as_guard_failure():
    """绕过负例：主域裸写 status / 直删 → bypassable → 校验必须报错。"""
    table_map = {"sales_orders": ["sales_order"]}
    source = '''
def rogue(ds):
    ds.execute("UPDATE sales_orders SET status = 'cancelled' WHERE id = ?", [1])
    ds.execute("DELETE FROM sales_orders WHERE id = ?", [2])
'''
    bypasses = rem.scan_sources(
        {"meta/services/rogue_sales_service.py": source}, table_map)
    payload = _payload(bypasses=bypasses)
    statuses = {rule["id"]: rule["status"] for rule in payload["rules"]}
    assert statuses["sales_order:state_transition:confirm"] == "bypassable"
    assert statuses["sales_order:deletion:delete_sales_order"] == "bypassable"
    assert statuses["sales_order:numbering:so_no"] == "enforced"

    problems = rem.validate_exemptions(
        payload, {"ratchet": {"initial_total": 0}, "exemptions": {}})
    assert any("主域存在 bypassable" in item for item in problems)


def test_exemption_rules_reject_main_domain_ratchet_increase_and_stale():
    disabled_docs = [
        ("sales_order.yaml", {
            "id": "sales_order",
            "rules": [{"id": "confirm", "type": "state_transition",
                       "enabled": False}],
        }),
    ]
    payload = _payload(docs=disabled_docs, exemptions={
        "ratchet": {"initial_total": 1},
        "exemptions": {
            "sales_order:state_transition:confirm": {
                "owner": "x", "expires_at": "2099-01-01", "reason": "main"},
        },
    })
    exemptions = {
        "ratchet": {"initial_total": 1},
        "exemptions": {
            "sales_order:state_transition:confirm": {
                "owner": "x", "expires_at": "2099-01-01", "reason": "main"},
        },
    }
    problems = rem.validate_exemptions(
        payload, exemptions, today=date(2026, 12, 16))
    assert any("主域存在 declared_only" in item for item in problems)
    assert any("主域规则不得豁免" in item for item in problems)

    enabled_docs = [
        ("item.yaml", {
            "id": "item",
            "rules": [{"id": "sku_required", "type": "validation"}],
        }),
    ]
    bad_exemptions = {
        "ratchet": {"initial_total": 1},
        "exemptions": {
            "item:validation:sku_required": {
                "owner": "", "expires_at": "2000-01-01", "reason": ""},
            "ghost:validation:missing": {
                "owner": "x", "expires_at": "2099-01-01", "reason": "ghost"},
        },
    }
    payload2 = rem.build_payload(
        docs=enabled_docs, bypasses=[], exemptions=bad_exemptions,
        kind_details={
            "validation": {
                "consumers": [{"module": "x.py", "symbol": "validate_record"}],
                "tests": ["test_x.py"],
                "consumer_ok": True,
                "test_ok": True,
            },
        },
    )
    problems2 = rem.validate_exemptions(
        payload2, bad_exemptions, today=date(2026, 12, 16))
    assert any("豁免数量 2 超过棘轮基线 1" in item for item in problems2)
    assert any("豁免缺少 owner" in item for item in problems2)
    assert any("豁免缺少 reason" in item for item in problems2)
    assert any("豁免已过期" in item for item in problems2)
    assert any("豁免指向不存在的规则" in item for item in problems2)
    assert any("豁免仅适用于 declared_only/untested" in item
               for item in problems2)


def test_exemption_ratchet_requires_tightening_when_reduced():
    payload = _payload(docs=[("item.yaml", {"id": "item", "rules": []})],
                       exemptions={"ratchet": {"initial_total": 0},
                                   "exemptions": {}})
    problems = rem.validate_exemptions(
        payload, {"ratchet": {"initial_total": 3}, "exemptions": {}},
        today=date(2026, 12, 16))
    assert any("需同步收紧 initial_total" in item for item in problems)
