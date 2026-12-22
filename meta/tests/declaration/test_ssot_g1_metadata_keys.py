# -*- coding: utf-8 -*-
"""[SSOT-G1 2026-12-22] 通用元数据键 / 消费者 / legacy_registry 注册文件测试。"""
from __future__ import annotations

import copy
import importlib
from pathlib import Path

import pytest

from meta.core import declaration_schema, yaml_compat as yaml
from meta.core.declaration_consumers import CONSUMERS, consumers_for, unconsumed_keys
from meta.core.legacy_registry import (
    REGISTRY_REL,
    build_registry,
    check_registry,
    render_registry,
    validate_entries,
)
from meta.tools import declaration_gate, metadata_model_lint

ROOT = Path(__file__).resolve().parents[3]
ORG_SCHEMA = ROOT / "meta" / "schemas" / "org.yaml"


def _load_org():
    with open(ORG_SCHEMA, "r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def test_g1_generic_keys_registered_in_known_keys_and_bo():
    bo_keys = declaration_schema.KNOWN_KEYS["bo"]
    for key in ("legacy_registry", "parity_registry", "write_owners"):
        assert key in bo_keys
    assert declaration_schema.KNOWN_KEYS["legacy_registry"]
    assert declaration_schema.KNOWN_KEYS["parity_registry"]
    assert declaration_schema.KNOWN_KEYS["write_owners"]
    assert declaration_schema.KNOWN_KEYS["field_projection"]
    assert declaration_schema.LEGACY_MODES
    assert declaration_schema.PARITY_SEVERITIES == frozenset({"error", "warn"})


def test_g1_valid_object_passes_and_unknown_keys_fail_closed():
    data = _load_org()
    assert declaration_schema.validate_declaration(data, source="org.yaml") == []
    bad = copy.deepcopy(data)
    bad["unknown_extra_key"] = 1
    issues = declaration_schema.validate_declaration(bad, source="org.yaml")
    assert any(i.key == "unknown_extra_key" for i in issues)

    bad_nested = copy.deepcopy(data)
    bad_nested["legacy_registry"][0]["unknown_nested"] = "x"
    issues = declaration_schema.validate_declaration(bad_nested, source="org.yaml")
    assert any("unknown_nested" in i.message for i in issues)

    bad_mode = copy.deepcopy(data)
    bad_mode["legacy_registry"][0]["mode"] = "not-a-mode"
    assert declaration_schema.validate_declaration(bad_mode, source="org.yaml")

    bad_parity = copy.deepcopy(data)
    bad_parity["parity_registry"][0]["severity"] = "fatal"
    assert declaration_schema.validate_declaration(bad_parity, source="org.yaml")

    bad_owner = copy.deepcopy(data)
    bad_owner["write_owners"][0]["readonly"] = "no"
    assert declaration_schema.validate_declaration(bad_owner, source="org.yaml")


def test_g1_unknown_nested_key_fails_in_metadata_model_lint():
    data = _load_org()
    data["legacy_registry"][0]["rogue_key"] = True
    report = metadata_model_lint.run_lint(docs=[("org.yaml", data)])
    assert report["ok"] is False
    assert any(v["rule"] == "L-M1" and "rogue_key" in v.get("where", "") +
               v.get("message", "")
               for v in report["violations"])


def test_g1_declaration_consumers_registered_and_importable():
    new_keys = ("bo.legacy_registry", "bo.parity_registry", "bo.write_owners",
                "legacy_registry", "parity_registry", "write_owners")
    for kind_key in new_keys:
        assert kind_key in CONSUMERS, kind_key
        for path in CONSUMERS[kind_key]:
            module_name, _, attr = path.rpartition(".")
            module = importlib.import_module(module_name)
            assert hasattr(module, attr), path
    assert unconsumed_keys() == {}
    for kind, key in (("bo", "legacy_registry"), ("bo", "parity_registry"),
                      ("bo", "write_owners")):
        assert consumers_for(kind, key)
    for kind in ("legacy_registry", "parity_registry", "write_owners"):
        assert consumers_for(kind, "canonical")


def test_g1_declaration_gate_zero_errors():
    assert declaration_gate.collect_errors(ROOT / "meta" / "schemas") == []
    assert declaration_gate.collect_consumer_errors() == []


def test_g1_legacy_registry_artifact_generated_and_check_passes():
    path = ROOT / REGISTRY_REL
    assert path.exists()
    assert check_registry(ROOT) == []
    registry = build_registry(ROOT)
    assert registry["legacy_fields"]
    assert registry["legacy_tables"]
    assert registry["entry_count"] == (
        len(registry["legacy_fields"]) + len(registry["legacy_tables"]))
    assert path.read_text(encoding="utf-8") == render_registry(registry)


def test_g1_legacy_registry_rejects_unknown_field_and_duplicates():
    cfg = yaml.safe_load(
        (ROOT / "meta" / "config" / "org_domain.yaml").read_text(encoding="utf-8"))
    fields = copy.deepcopy(cfg["legacy_fields"])
    fields.append({
        "object": "org", "field": "no_such_field", "canonical": "x",
        "mode": "legacy_only", "removal_gate": "gate",
    })
    problems = validate_entries(ROOT, fields, cfg["legacy_tables"])
    assert any("no_such_field" in p for p in problems)
    dup = copy.deepcopy(cfg["legacy_fields"])
    dup.append(copy.deepcopy(dup[0]))
    problems = validate_entries(ROOT, dup, cfg["legacy_tables"])
    assert any("重复" in p for p in problems)
