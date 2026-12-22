# -*- coding: utf-8 -*-
"""[OMC-M3 2026-12-22] ssot_lint 单一审计出口 + 4 类键故障注入（AC-OMC-20）。"""
from __future__ import annotations

import copy
import json

from meta.core import declaration_consumers
from meta.tools import metadata_model_lint, ssot_lint

_SKIP_SLOW = ("identity", "ui_view_config", "declaration_gate", "org_domain")


def _mutate(label, mutate):
    docs = metadata_model_lint._iter_docs(None)
    out = []
    for lbl, raw in docs:
        if lbl == label:
            raw = copy.deepcopy(raw)
            mutate(raw)
        out.append((lbl, raw))
    return out


def _field(raw, field_id):
    for item in raw.get("fields") or ():
        if isinstance(item, dict) and item.get("id") == field_id:
            return item
    raise AssertionError("field not found: %s" % field_id)


def test_fast_report_structure_and_skipped_artifacts():
    report = ssot_lint.run_report(
        fast=True, skip=("ui_view_config", "declaration_gate", "org_domain"))
    assert report["ok"] is True
    assert set(report["packs"]) == {"org", "identity"}
    assert report["packs"]["org"]["ok"] is True
    assert report["packs"]["identity"]["ok"] is True
    assert report["summary"]["packs"] == 2
    assert report["summary"]["checks"] == 5
    assert report["summary"]["profile"] == "fast"
    assert {"sync_schema", "tenant_tables", "uid_type_codes",
            "party_merge_registry", "legacy_registry"} <= set(report["summary"]["skipped"])
    assert all(item.get("skipped") is True for item in report["checks"])
    # 单一出口报告可完整 JSON 序列化（审计落盘）
    dumped = json.dumps(report, ensure_ascii=False)
    assert '"packs"' in dumped and '"checks"' in dumped


def test_fast_report_runs_metadata_checks_in_process(monkeypatch):
    monkeypatch.setattr(ssot_lint, "_run_identity_pack", lambda root: {
        "ok": True, "summary": {"issues": 0}, "issues": []})
    monkeypatch.setattr(ssot_lint, "_check_ui_view_config", lambda docs: [])
    monkeypatch.setattr(ssot_lint, "_check_declaration_gate", lambda: [])
    monkeypatch.setattr(ssot_lint, "_check_org_domain", lambda: [])
    report = ssot_lint.run_report(fast=True)
    assert report["ok"] is True, report["summary"]["failed"]
    checks = {item["id"]: item for item in report["checks"]}
    for check_id in ("ui_view_config", "declaration_gate", "org_domain"):
        assert checks[check_id]["ok"] is True
        assert checks[check_id]["errors"] == []
    for check_id in ("sync_schema", "tenant_tables", "uid_type_codes", "party_merge_registry"):
        assert checks[check_id]["skipped"] is True


def test_fault_injection_delete_declaration_caught():
    docs = _mutate("org.yaml", lambda raw: raw.pop("tenancy", None))
    report = ssot_lint.run_report(docs=docs, fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    assert "org" in report["summary"]["failed"]
    rules = [v["rule"] for v in report["packs"]["org"]["violations"]]
    assert "L-M3" in rules


def test_fault_injection_wrong_value_caught():
    def mutate(raw):
        raw["lifecycle"] = {"status": "draft"}

    docs = _mutate("org.yaml", mutate)
    report = ssot_lint.run_report(docs=docs, fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    violations = report["packs"]["org"]["violations"]
    assert any(v["rule"] == "L-M2" and "lifecycle.status" in v["message"] for v in violations)


def test_fault_injection_remove_consumer_caught(monkeypatch):
    monkeypatch.delitem(declaration_consumers.CONSUMERS, "field.deprecated")
    report = ssot_lint.run_report(fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    violations = report["packs"]["org"]["violations"]
    assert any(v["rule"] == "L-M2" and "field.deprecated" in v["message"] for v in violations)


def test_fault_injection_delete_relation_caught():
    def mutate(raw):
        raw["relations"] = []

    docs = _mutate("org_unit.yaml", mutate)
    report = ssot_lint.run_report(docs=docs, fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    violations = report["packs"]["org"]["violations"]
    assert any(v["rule"] == "L-M8" for v in violations)


def test_fault_injection_enum_drift_caught():
    def mutate(raw):
        field = _field(raw, "org_type")
        field["enum_values"] = [v for v in field["enum_values"] if v != "department"]

    docs = _mutate("org_unit.yaml", mutate)
    report = ssot_lint.run_report(docs=docs, fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    violations = report["packs"]["org"]["violations"]
    assert any(v["rule"] == "L-M6" for v in violations)


def test_failed_metadata_check_reported(monkeypatch):
    monkeypatch.setattr(ssot_lint, "_check_org_domain",
                        lambda: ["injected gate failure"])
    report = ssot_lint.run_report(
        fast=True, skip=("identity", "ui_view_config", "declaration_gate"))
    assert report["ok"] is False
    assert "org_domain" in report["summary"]["failed"]
    check = next(item for item in report["checks"]
                 if item["id"] == "org_domain")
    assert check["errors"] == ["injected gate failure"]


def test_cli_json_and_out_file(tmp_path, capsys):
    out_file = tmp_path / "ssot_report.json"
    code = ssot_lint.main([
        "--fast", "--skip", ",".join(_SKIP_SLOW), "--json", "--out", str(out_file)])
    assert code == 0
    captured = capsys.readouterr()
    assert '"ok": true' in captured.out
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["summary"]["profile"] == "fast"


def test_legacy_cli_aliases_preserved():
    from meta.tools import masterdata_relation_lint, org_model_lint
    assert org_model_lint.run_lint is metadata_model_lint.run_lint
    assert callable(org_model_lint.main)
    assert callable(masterdata_relation_lint.main)
    assert callable(masterdata_relation_lint.collect_issues)


def test_ac_omc_15_deleted_pack_rule_fails(monkeypatch):
    monkeypatch.setattr(
        metadata_model_lint, "RULES",
        tuple(r for r in metadata_model_lint.RULES if r != "L-M8"))
    report = ssot_lint.run_report(fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    assert report["packs"]["org"]["ok"] is False
    assert any("L-M8" in err for err in report["summary"]["pack_errors"])


def test_ac_omc_15_undeclared_rule_reference_fails(monkeypatch):
    monkeypatch.setattr(
        metadata_model_lint, "RULES",
        tuple(metadata_model_lint.RULES) + ("L-M9",))
    report = ssot_lint.run_report(fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    assert any("L-M9" in err and "未声明" in err
               for err in report["summary"]["pack_errors"])


def test_ac_omc_15_required_pack_removal_fails(monkeypatch):
    monkeypatch.delitem(ssot_lint.DOMAIN_PACKS, "identity")
    report = ssot_lint.run_report(fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is False
    assert any("identity" in err for err in report["summary"]["pack_errors"])
    assert "pack_registry" in report["summary"]["failed"]


def test_ac_omc_16_new_pack_only_declaration_and_registration(monkeypatch):
    import sys
    import types
    fake = types.ModuleType("meta.tools._fake_domain_rules")
    fake.RULES = ("AUDIT-01",)
    monkeypatch.setitem(sys.modules, "meta.tools._fake_domain_rules", fake)
    monkeypatch.setitem(
        ssot_lint.DOMAIN_PACKS,
        "audit_demo",
        ssot_lint.DomainPack(
            id="audit_demo",
            module="meta.tools._fake_domain_rules",
            rules=("AUDIT-01",),
            runner=lambda root: {
                "ok": True,
                "summary": {"by_rule": {"AUDIT-01": 0}},
                "issues": [],
            },
            inputs="root",
        ),
    )
    report = ssot_lint.run_report(fast=True, skip=_SKIP_SLOW)
    assert report["ok"] is True, report["summary"]["pack_errors"]
    assert report["packs"]["audit_demo"]["ok"] is True
    assert report["summary"]["packs"] == 2
