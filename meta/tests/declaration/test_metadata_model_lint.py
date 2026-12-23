# -*- coding: utf-8 -*-
"""[OMC-M2 2026-12-22] 元数据模型 lint L-M1~L-M8 正反用例（含故障注入）。

每条规则至少 1 个反例：注入删除声明 / 改错值 / 去消费者后必须被捕获；
真实组织域 schema 必须 0 违规。
"""
from __future__ import annotations

import copy

from meta.core import declaration_consumers
from meta.tools import metadata_model_lint, validate_ui_view_config


def _real_docs():
    return metadata_model_lint._iter_docs(None)


def _mutate(label, mutate):
    docs = _real_docs()
    out = []
    hit = False
    for lbl, raw in docs:
        if lbl == label:
            raw = copy.deepcopy(raw)
            mutate(raw)
            hit = True
        out.append((lbl, raw))
    assert hit, label
    return out


def _field(raw, field_id):
    for item in raw.get("fields") or ():
        if isinstance(item, dict) and item.get("id") == field_id:
            return item
    raise AssertionError("field not found: %s" % field_id)


def _rules(result):
    return [v["rule"] for v in result["violations"]]


def _messages(result, rule):
    return [v["message"] for v in result["violations"] if v["rule"] == rule]


def test_real_org_domain_is_clean():
    result = metadata_model_lint.run_lint()
    assert result["ok"] is True, result["violations"]
    assert result["summary"]["violations"] == 0
    assert result["summary"]["objects"] == 17
    for rule in metadata_model_lint.RULES:
        assert result["summary"]["by_rule"][rule] == 0


def test_exemptions_are_explicit_with_reason():
    result = metadata_model_lint.run_lint()
    exemptions = result["exemptions"]
    assert result["summary"]["exemptions"]["L-M4"] == 9
    assert result["summary"]["exemptions"]["L-M5"] == 3
    assert result["summary"]["exemptions"]["L-M8"] == 11
    assert len(exemptions) == 23
    assert all(str(item.get("reason") or "").strip() for item in exemptions)


def test_l1_unknown_object_field_projection_keys_caught():
    def mutate(raw):
        raw["bogus_key"] = 1
        _field(raw, "code")["bogus_field_key"] = 1
        _field(raw, "parent_id")["projection_source"]["bogus_subkey"] = 1

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate))
    assert result["ok"] is False
    messages = _messages(result, "L-M1")
    assert any("bogus_key" in m for m in messages)
    assert any("bogus_field_key" in m for m in messages)
    assert any("bogus_subkey" in m for m in messages)


def test_l1_unknown_guard_state_relation_keys_caught():
    def mutate(raw):
        raw.setdefault("guards", []).append({"name": "org_party_mirror", "bogus": 1})
        raw["states"][0]["bogus"] = 1
        _field(raw, "parent_id")
        raw["relations"][0]["bogus"] = 1

    result = metadata_model_lint.run_lint(_mutate("org_unit.yaml", mutate))
    assert result["ok"] is False
    messages = _messages(result, "L-M1")
    assert len(messages) >= 3


def test_l2_removed_consumer_caught(monkeypatch):
    assert "field.deprecated" in declaration_consumers.CONSUMERS
    monkeypatch.delitem(declaration_consumers.CONSUMERS, "field.deprecated")
    result = metadata_model_lint.run_lint()
    assert result["ok"] is False
    messages = _messages(result, "L-M2")
    assert any("field.deprecated" in m for m in messages)


def test_l2_removed_object_lifecycle_consumer_caught(monkeypatch):
    monkeypatch.delitem(declaration_consumers.CONSUMERS, "bo.lifecycle")
    result = metadata_model_lint.run_lint()
    assert result["ok"] is False
    messages = _messages(result, "L-M2")
    assert any("lifecycle" in m for m in messages)


def test_l2_invalid_values_caught():
    def mutate(raw):
        raw["lifecycle"] = {"status": "draft"}
        field = _field(raw, "parent_id")
        field["projection_source"]["mode"] = "copy"
        field["semantic_role"] = "bogus_role"
        field["deprecated_since"] = 20261222
        field["deprecated_message"] = "  "

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate))
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M2"))
    assert "lifecycle.status" in messages
    assert "projection_source.mode" in messages
    assert "semantic_role" in messages
    assert "deprecated_since" in messages
    assert "deprecated_message" in messages


def test_l2_unknown_guard_name_caught():
    def mutate(raw):
        raw["guards"][0]["name"] = "bogus_guard_not_registered"

    result = metadata_model_lint.run_lint(_mutate("org_hierarchy.yaml", mutate))
    assert result["ok"] is False
    messages = _messages(result, "L-M2")
    assert any("bogus_guard_not_registered" in m for m in messages)


def test_l3_deleted_tenancy_and_exempt_reason_caught():
    def mutate_org(raw):
        raw.pop("tenancy", None)

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate_org))
    assert result["ok"] is False
    assert any("tenancy" in m for m in _messages(result, "L-M3"))

    def mutate_functions(raw):
        raw.pop("tenancy_reason", None)

    result = metadata_model_lint.run_lint(_mutate("org_functions.yaml", mutate_functions))
    assert result["ok"] is False
    assert any("tenancy_reason" in m for m in _messages(result, "L-M3"))


def test_l3_tenancy_registry_mismatch_caught():
    def mutate(raw):
        raw["tenancy"] = "shared" if raw.get("tenancy") != "shared" else "tenant"

    result = metadata_model_lint.run_lint(_mutate("org_unit.yaml", mutate))
    assert result["ok"] is False
    assert any("不一致" in m for m in _messages(result, "L-M3"))


def test_l4_master_data_governance_gaps_caught():
    def mutate_org(raw):
        raw.pop("master_data_profile", None)

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate_org))
    assert result["ok"] is False
    assert any("master_data_profile" in m for m in _messages(result, "L-M4"))

    def mutate_policy(raw):
        raw.pop("deletion_policy", None)

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate_policy))
    assert result["ok"] is False
    assert any("deletion_policy" in m for m in _messages(result, "L-M4"))

    def mutate_mastered(raw):
        raw.pop("mastered_by", None)

    result = metadata_model_lint.run_lint(_mutate("org_unit.yaml", mutate_mastered))
    assert result["ok"] is False
    assert any("mastered_by" in m for m in _messages(result, "L-M4"))


def test_l4_internal_object_exempt_but_view_skipped():
    def mutate(raw):
        raw.pop("master_data_profile", None)

    # org_hierarchy 在内部对象豁免表内：删除 mdp 不报错（仅记录豁免）
    result = metadata_model_lint.run_lint(_mutate("org_hierarchy.yaml", mutate))
    assert result["ok"] is True

    # 视图对象表级规则豁免
    result = metadata_model_lint.run_lint(_mutate("org_legal_entity.yaml", mutate))
    assert result["ok"] is True


def test_l5_deleted_states_and_invalid_transition_caught():
    def mutate_delete(raw):
        raw.pop("states", None)
        raw.pop("transitions", None)

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate_delete))
    assert result["ok"] is False
    assert any("states" in m for m in _messages(result, "L-M5"))

    def mutate_bad(raw):
        raw["transitions"][0]["to"] = "ghost_state"

    result = metadata_model_lint.run_lint(_mutate("org_unit.yaml", mutate_bad))
    assert result["ok"] is False
    assert any("ghost_state" in m for m in _messages(result, "L-M5"))

    def mutate_hierarchy_def(raw):
        raw["transitions"][0]["from"] = "ghost_from"

    result = metadata_model_lint.run_lint(_mutate("org_hierarchy_def.yaml", mutate_hierarchy_def))
    assert result["ok"] is False
    assert any("ghost_from" in m for m in _messages(result, "L-M5"))


def test_l5_duplicate_action_caught():
    def mutate(raw):
        raw["transitions"].append(copy.deepcopy(raw["transitions"][0]))

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate))
    assert result["ok"] is False
    assert any("重复" in m for m in _messages(result, "L-M5"))


def test_l6_inline_enum_drift_caught():
    def mutate(raw):
        field = _field(raw, "org_type")
        field["enum_values"] = [v for v in field["enum_values"] if v != "department"]

    result = metadata_model_lint.run_lint(_mutate("org_unit.yaml", mutate))
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M6"))
    assert "hcm_org_unit_type" in messages
    assert "不一致" in messages


def test_l6_config_policy_drift_caught(monkeypatch):
    from meta.core import org_domain

    monkeypatch.setattr(
        org_domain,
        "load_config",
        lambda: {
            "org_kind_policy": {"legal_entity": {}},
            "subtypes_by_kind": {"legal_entity": ["not_a_subtype"]},
            "org_role_policy": {"manager_code": "ghost_role", "primary_role_codes": ["ghost_role"]},
        },
    )
    result = metadata_model_lint.run_lint()
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M6"))
    assert "not_a_subtype" in messages
    assert "ghost_role" in messages


def test_l6_duplicate_enum_code_caught(monkeypatch):
    from meta.migrations import v185__employee_master

    dup = ("dup_enum_type", "dup", "", (("a", "A"), ("a", "Again")))
    monkeypatch.setattr(v185__employee_master, "ENUM_SEEDS",
                        tuple(v185__employee_master.ENUM_SEEDS) + (dup,))
    result = metadata_model_lint.run_lint()
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M6"))
    assert "dup_enum_type" in messages
    assert "重复 code" in messages


def test_l7_deprecated_field_in_editable_form_caught():
    def mutate(raw):
        columns = raw["ui_view_config"]["form"]["sections"][0]["columns"]
        columns.append({"field": "org_type"})

    docs = _mutate("org.yaml", mutate)
    result = metadata_model_lint.run_lint(docs)
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M7"))
    assert "org_type" in messages

    # validate_docs 单一实现已接入 contract 违规
    ui_result = validate_ui_view_config.validate_docs(docs)
    assert any("org_type" in item[2] for item in ui_result["contract"])


def test_l7_frozen_object_form_and_compat_filter_caught():
    def mutate_frozen(raw):
        raw["ui_view_config"] = {
            "form": {"sections": [{"columns": [{"field": "id"}]}]}
        }

    result = metadata_model_lint.run_lint(_mutate("org_hierarchy.yaml", mutate_frozen))
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M7"))
    assert "lifecycle=frozen" in messages

    def mutate_filter(raw):
        raw["ui_view_config"]["list"].setdefault("filters", []).append("org_type")

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate_filter))
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M7"))
    assert "org_type" in messages
    assert "筛选" in messages


def test_l7_conditional_readonly_binding_is_accepted():
    docs = _real_docs()
    org = next(raw for label, raw in docs if label == "org.yaml")
    assert any(
        field.get("id") == "parent_id" and field.get("projection_source")
        for field in org["fields"] if isinstance(field, dict)
    )
    # org.parent_id 在表单但由 readonly_bindings 条件只读绑定覆盖 → 不报
    assert validate_ui_view_config.validate_org_ui_semantics(docs) == []


def test_l8_deleted_core_relations_and_source_field_caught():
    def mutate_empty(raw):
        raw["relations"] = []

    result = metadata_model_lint.run_lint(_mutate("org_unit.yaml", mutate_empty))
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M8"))
    assert "核心关系对象" in messages
    assert "外键列" in messages

    def mutate_source(raw):
        raw["relations"][0]["source_field"] = "ghost_field"

    result = metadata_model_lint.run_lint(_mutate("org_member.yaml", mutate_source))
    assert result["ok"] is False
    assert any("ghost_field" in m for m in _messages(result, "L-M8"))


def test_l8_uncovered_fk_field_caught():
    def mutate(raw):
        raw["fields"].append({
            "id": "ghost_ref_id", "name": "幽灵引用", "type": "string",
            "db_column": "ghost_ref_id",
        })

    result = metadata_model_lint.run_lint(_mutate("org.yaml", mutate))
    assert result["ok"] is False
    messages = "\n".join(_messages(result, "L-M8"))
    assert "ghost_ref_id" in messages


def test_cli_json_output(capsys):
    code = metadata_model_lint.main(["--json"])
    assert code == 0
    captured = capsys.readouterr()
    assert '"ok": true' in captured.out
    assert 'L-M1' in captured.out
