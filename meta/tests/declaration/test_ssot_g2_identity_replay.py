# -*- coding: utf-8 -*-
"""[SSOT-G2 2026-12-22] 通用规则在身份/角色域回放：缺口修复与规则非特例证明。"""
from __future__ import annotations

from pathlib import Path

import yaml

from meta.core.legacy_registry import (
    build_registry,
    check_registry,
    render_registry,
    REGISTRY_REL,
)
from meta.tools import masterdata_relation_lint as lint
from meta.tools.ssot_lint import DOMAIN_PACKS

ROOT = Path(__file__).resolve().parents[3]


def _write_schema(root: Path, name: str, data: dict) -> None:
    schema_dir = root / "meta" / "schemas"
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / (name + ".yaml")).write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def _write_identity_config(root: Path, entries: list) -> None:
    config_dir = root / "meta" / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "identity_domain.yaml").write_text(
        yaml.safe_dump(
            {"version": 1, "legacy_fields": entries, "legacy_tables": []},
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def test_g2_repo_identity_pack_rules_and_contracts_pass():
    assert DOMAIN_PACKS["identity"].rules == lint.RULES
    assert "IDR-REL-07" in lint.RULES
    assert "IDR-REL-08" in lint.RULES
    assert lint.lint_identity_contracts(ROOT) == []
    assert lint.collect_issues(ROOT) == []


def test_g2_vendor_payment_term_relation_symmetric_with_customer():
    schemas = lint.load_schemas(ROOT)
    for object_id in ("customer_account", "vendor_account"):
        relations = schemas[object_id].get("relations") or []
        matched = [
            r for r in relations
            if r.get("source_field") == "default_payment_term_id"
            and r.get("target") == "payment_term"
        ]
        assert matched, f"{object_id} 缺少 default_payment_term_id -> payment_term 关系"


def test_g2_identity_deprecated_fields_registered_in_legacy_registry():
    registry = build_registry(ROOT)
    by_pair = {
        (entry.get("object"), entry.get("field")): entry
        for entry in registry["legacy_fields"]
    }
    assert ("org", "org_type") in by_pair  # 组织域条目仍在（多域合并）
    expected_modes = {
        ("employee", "position_id"): "read_only_projection",
        ("resource", "party_id"): "legacy_only",
        ("resource", "person_ref"): "legacy_only",
    }
    for pair, mode in expected_modes.items():
        assert pair in by_pair, f"未登记 deprecated 字段: {pair}"
        assert by_pair[pair]["mode"] == mode
    assert check_registry(ROOT) == []
    assert (ROOT / REGISTRY_REL).read_text(encoding="utf-8") == render_registry(registry)


def test_g2_deprecated_field_without_registry_is_rejected(tmp_path):
    _write_identity_config(tmp_path, [{
        "object": "party", "field": "name", "canonical": "party.name",
        "mode": "legacy_only", "removal_gate": "gate",
    }])
    schemas = {
        "party": {
            "id": "party",
            "fields": [
                {"id": "id"},
                {"id": "name"},
                {"id": "old_ref", "deprecated": True},
            ],
            "relations": [],
        }
    }
    _write_schema(tmp_path, "party", schemas["party"])
    issues = lint.lint_identity_contracts(tmp_path, schemas)
    messages = [item["message"] for item in issues if item["rule"] == "IDR-REL-07"]
    assert any("party.old_ref" in msg for msg in messages)


def test_g2_invalid_semantic_role_is_rejected(tmp_path):
    _write_identity_config(tmp_path, [{
        "object": "party", "field": "name", "canonical": "party.name",
        "mode": "legacy_only", "removal_gate": "gate",
    }])
    schemas = {
        "party": {
            "id": "party",
            "fields": [
                {"id": "id"},
                {"id": "name"},
                {"id": "org_id", "semantic_role": "bogus_role"},
                {"id": "merged_into_party_id", "semantic_role": "merge_redirect"},
            ],
            "relations": [],
        }
    }
    _write_schema(tmp_path, "party", schemas["party"])
    issues = lint.lint_identity_contracts(tmp_path, schemas)
    role_issues = [item for item in issues if item["rule"] == "IDR-REL-08"]
    assert len(role_issues) == 1
    assert "party.org_id" in role_issues[0]["message"]
