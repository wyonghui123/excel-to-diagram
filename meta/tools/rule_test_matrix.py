# -*- coding: utf-8 -*-
"""规则测试矩阵自动生成器（B20）。

从 git tracked 的 `meta/schemas/*.yaml` 为 top 域对象生成确定性矩阵：
  - 状态机：每条声明边至少 1 条合法迁移用例 + 未知动作非法用例；
  - 字段状态策略：每状态 readonly 字段 + 一个可编辑字段用例；
  - 删除策略：级联/限制声明 + 无引用放行（有 restrict_on 时附阻断用例）；
  - 编号：种子/单据编号声明 → 取号样例与跳号样例；
  - 审批：审批元数据 + 策略快照命中/不命中用例。

产物：
  - `meta/generated/rule_test_matrix.json`
  - `meta/tests/generated/test_rule_matrix_top_domains.py`（DO NOT EDIT）

用法：
  python -m meta.tools.rule_test_matrix --write
  python -m meta.tools.rule_test_matrix --check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.tools.rule_execution_matrix import (
    MAIN_DOMAIN_OBJECTS,
    ROOT,
    load_tracked_schema_docs,
)

OUT_JSON = ROOT / "meta" / "generated" / "rule_test_matrix.json"
OUT_TEST = ROOT / "meta" / "tests" / "generated" / "test_rule_matrix_top_domains.py"
GENERATOR = "meta/tools/rule_test_matrix.py"
REFERENCE_DATE = "2026-12-16"

GENERATED_TEST_TEMPLATE = '''# -*- coding: utf-8 -*-
"""DO NOT EDIT — B20 自动生成的 top 域规则测试矩阵。

生成器：%%GENERATOR%%
重生成：python -m meta.tools.rule_test_matrix --write
"""
import json
import sqlite3

import pytest

import meta.core.rule_dry_run as rule_dry_run
import meta.tools.rule_test_matrix as _rule_test_matrix

pytestmark = pytest.mark.unit

_MATRIX_JSON = r\'\'\'%%MATRIX_JSON%%\'\'\'
_MATRIX = json.loads(_MATRIX_JSON)
_CASES = _MATRIX["cases"]


def test_matrix_digest_fresh():
    fresh = _rule_test_matrix.build_matrix()
    assert fresh["digest"] == _MATRIX["digest"]
    assert fresh == _MATRIX


def test_matrix_declares_do_not_edit_header():
    assert "DO NOT EDIT" in __doc__
    assert "%%GENERATOR%%" in __doc__


@pytest.mark.parametrize(
    "case", _CASES["transitions_legal"],
    ids=[c["case_id"] for c in _CASES["transitions_legal"]],
)
def test_transition_legal(case):
    result = rule_dry_run.dry_run_transition(
        case["object_type"], case["action"], case["record"], record_id=1)
    assert result["ok"] is True, (case["case_id"], result)
    assert result["to_state"] == case["to_state"], case["case_id"]
    assert result["from_state"] == case["from_state"], case["case_id"]
    assert result["dry_run"] is True


@pytest.mark.parametrize(
    "case", _CASES["transitions_illegal"],
    ids=[c["case_id"] for c in _CASES["transitions_illegal"]],
)
def test_transition_illegal(case):
    result = rule_dry_run.dry_run_transition(
        case["object_type"], case["action"], case["record"], record_id=1)
    assert result["ok"] is False, (case["case_id"], result)
    assert result["message"], case["case_id"]


def test_transition_coverage():
    for machine in _CASES["state_machines"]:
        object_type = machine["object_type"]
        legal = [c for c in _CASES["transitions_legal"]
                 if c["object_type"] == object_type]
        illegal = [c for c in _CASES["transitions_illegal"]
                   if c["object_type"] == object_type]
        assert len(machine["edges"]) == machine["transition_count"], object_type
        assert illegal, object_type
        covered = {(c["action"], c["from_state"], c["to_state"]) for c in legal}
        assert covered == {
            (e["action"], from_state, e["to_state"])
            for e in machine["edges"]
            for from_state in e["from_states"]
        }, object_type


@pytest.mark.parametrize(
    "case", _CASES["state_field_policies"],
    ids=[c["case_id"] for c in _CASES["state_field_policies"]],
)
def test_state_field_policies(case):
    declared = rule_dry_run._meta_object(case["object_type"])
    assert declared is not None
    for field_id in case["readonly_fields"]:
        result = rule_dry_run.dry_run_field_policy(
            case["object_type"], field_id, state=case["state"])
        assert result["ok"] is True, (case["case_id"], field_id, result)
        assert result["editable"] is False, (case["case_id"], field_id)
    if case.get("editable_field"):
        result = rule_dry_run.dry_run_field_policy(
            case["object_type"], case["editable_field"], state=case["state"])
        assert result["ok"] is True, (case["case_id"], result)
        assert result["editable"] is True, (case["case_id"], result)


@pytest.mark.parametrize(
    "case", _CASES["deletion"],
    ids=[c["case_id"] for c in _CASES["deletion"]],
)
def test_deletion_policy(case):
    unblocked = rule_dry_run.dry_run_deletion(case["object_type"])
    assert unblocked["ok"] is True, case["case_id"]
    assert unblocked["deletable"] == case["unblocked"]["deletable"], case["case_id"]
    assert unblocked["cascade_delete"] == case["cascade_delete"], case["case_id"]
    assert unblocked["mode"] == case["mode"], case["case_id"]
    for blocked in case.get("blocked", []):
        refs = {
            (item["table"], item["foreign_key"]): item["count"]
            for item in blocked["references"]
        }
        result = rule_dry_run.dry_run_deletion(case["object_type"], references=refs)
        assert result["ok"] is True, case["case_id"]
        assert result["deletable"] is False, (case["case_id"], blocked)
        blocked_keys = {(v["table"], v["foreign_key"]) for v in result["blocked_by"]}
        expected_keys = {(item["table"], item["foreign_key"])
                         for item in blocked["references"]}
        assert blocked_keys == expected_keys, case["case_id"]


@pytest.mark.parametrize(
    "case", _CASES["numbering"],
    ids=[c["case_id"] for c in _CASES["numbering"]],
)
def test_numbering_preview(case):
    date_values = {case["date_field"]: "%%DATE%%"} if case["date_field"] else {}
    first = rule_dry_run.dry_run_numbering(
        case["object_type"], sequence=case["config"],
        field_values=case.get("field_values") or None,
        date_values=date_values, current_value=None)
    assert first["ok"] is True, (case["case_id"], first)
    assert first["sample"] == case["expected_sample"], case["case_id"]
    jump = rule_dry_run.dry_run_numbering(
        case["object_type"], sequence=case["config"],
        field_values=case.get("field_values") or None,
        date_values=date_values, current_value=case["jump_current_value"])
    assert jump["ok"] is True, (case["case_id"], jump)
    assert jump["sample"] == case["expected_jump_sample"], case["case_id"]
    assert jump["next_value"] == case["expected_jump_next"], case["case_id"]


def test_numbering_preview_no_database_side_effect(monkeypatch):
    def _forbid(*args, **kwargs):
        raise AssertionError("dry-run 不应连接 sqlite")

    monkeypatch.setattr(sqlite3, "connect", _forbid)
    for case in _CASES["numbering"]:
        date_values = {case["date_field"]: "%%DATE%%"} if case["date_field"] else {}
        result = rule_dry_run.dry_run_numbering(
            case["object_type"], sequence=case["config"],
            field_values=case.get("field_values") or None,
            date_values=date_values, current_value=None)
        assert result["ok"] is True, (case["case_id"], result)


@pytest.mark.parametrize(
    "case", _CASES["approval"],
    ids=[c["case_id"] for c in _CASES["approval"]],
)
def test_approval_meta_and_snapshot(case):
    result = rule_dry_run.dry_run_approval(
        case["object_type"], case["record"], policies=None)
    assert result["ok"] is True, (case["case_id"], result)
    assert result["required"] is False, case["case_id"]
    assert result["reason"] == case["no_snapshot_reason"], case["case_id"]
    assert result["amount"] == case["expected_amount"], case["case_id"]
    if not case["has_approval_meta"]:
        return
    matched = rule_dry_run.dry_run_approval(
        case["object_type"], case["record"],
        policies=[case["matched_policy"]])
    assert matched["ok"] is True, (case["case_id"], matched)
    assert matched["required"] is True, (case["case_id"], matched)
    assert matched["policy_code"] == "GEN_POLICY", case["case_id"]
    assert matched["steps"], case["case_id"]
    unmatched = rule_dry_run.dry_run_approval(
        case["object_type"], case["record"],
        policies=[case["unmatched_policy"]])
    assert unmatched["ok"] is True, (case["case_id"], unmatched)
    assert unmatched["required"] is False, case["case_id"]
    assert unmatched["reason"] == "no_policy", case["case_id"]


def test_simulate_has_no_side_effects(monkeypatch):
    def _forbid(*args, **kwargs):
        raise AssertionError("dry-run 不应连接 sqlite")

    monkeypatch.setattr(sqlite3, "connect", _forbid)
    case = _CASES["transitions_legal"][0]
    record = dict(case["record"])
    before = json.dumps(record, sort_keys=True)
    result = rule_dry_run.simulate(
        case["object_type"], case["action"], record=record,
        field_state=case["from_state"])
    assert result["dry_run"] is True
    assert json.dumps(record, sort_keys=True) == before
'''


def _canonical(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _digest(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _doc_index(docs) -> Dict[str, Dict[str, Any]]:
    index: Dict[str, Dict[str, Any]] = {}
    for fname, raw in docs:
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        object_id = str(raw.get("id") or "").strip()
        if object_id:
            index[object_id] = raw
    return index


def _transition_groups(object_id: str, raw: Dict[str, Any]
                       ) -> List[Tuple[str, List[Dict[str, Any]]]]:
    groups: List[Tuple[str, List[Dict[str, Any]]]] = []
    items = raw.get("transitions")
    if isinstance(items, list) and items:
        groups.append((object_id, [i for i in items if isinstance(i, dict)]))
    line_items = raw.get("line_transitions")
    if isinstance(line_items, list) and line_items:
        line_object = str((raw.get("document") or {}).get("line_object") or "")
        if line_object:
            groups.append((line_object, [
                i for i in line_items if isinstance(i, dict)
            ]))
    return groups


def _from_states(item: Dict[str, Any]) -> List[str]:
    raw = item.get("from")
    if raw is None:
        raw = item.get("from_state")
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return [str(x) for x in raw]
    return []


def _applies_to(item: Dict[str, Any]) -> Dict[str, List[str]]:
    raw = item.get("applies_to")
    if not isinstance(raw, dict):
        return {}
    channels = raw.get("channels")
    sources = raw.get("source_types")
    result: Dict[str, List[str]] = {}
    if isinstance(channels, (list, tuple)) and channels:
        result["channels"] = [str(c) for c in channels]
    if isinstance(sources, (list, tuple)) and sources:
        result["source_types"] = [str(s) for s in sources]
    return result


def _transition_case_record(from_state: str, applies: Dict[str, List[str]],
                            has_concurrency: bool) -> Dict[str, Any]:
    record: Dict[str, Any] = {"status": from_state, "id": 1}
    if has_concurrency:
        record["version"] = 1
    if applies.get("channels"):
        record["execution_channel"] = applies["channels"][0]
    if applies.get("source_types"):
        record["source_object_type"] = applies["source_types"][0]
    return record


def _collect_transitions(index: Dict[str, Dict[str, Any]]
                         ) -> Tuple[Dict[str, Any], List[Dict[str, Any]],
                                    List[Dict[str, Any]]]:
    machines: List[Dict[str, Any]] = []
    legal: List[Dict[str, Any]] = []
    illegal: List[Dict[str, Any]] = []

    transition_groups: List[Tuple[str, str, List[Dict[str, Any]], Dict[str, Any]]] = []
    for object_id in MAIN_DOMAIN_OBJECTS:
        raw = index.get(object_id)
        if not raw:
            continue
        for transition_object, items in _transition_groups(object_id, raw):
            transition_groups.append(
                (object_id, transition_object, items, raw))

    for parent_id, transition_object, items, parent_raw in transition_groups:
        transition_object_raw = index.get(transition_object) or {}
        has_concurrency = bool(
            parent_raw.get("concurrency") or transition_object_raw.get("concurrency"))
        edges: List[Dict[str, Any]] = []
        for index_no, item in enumerate(items):
            action = str(item.get("action") or "")
            to_state = str(item.get("to") or item.get("to_state") or "")
            from_states = _from_states(item)
            if not action or not to_state or not from_states:
                continue
            applies = _applies_to(item)
            edges.append({
                "action": action, "to_state": to_state,
                "from_states": from_states, "applies_to": applies,
            })
            for from_state in from_states:
                legal.append({
                    "case_id": "{0}:{1}:{2}:{3}->{4}:{5}".format(
                        parent_id, transition_object, index_no,
                        from_state, to_state, action),
                    "parent_object": parent_id,
                    "object_type": transition_object,
                    "action": action,
                    "from_state": from_state,
                    "to_state": to_state,
                    "record": _transition_case_record(
                        from_state, applies, has_concurrency),
                })
        if not edges:
            continue
        states = sorted({s for edge in edges for s in edge["from_states"]}
                        | {edge["to_state"] for edge in edges})
        machines.append({
            "parent_object": parent_id,
            "object_type": transition_object,
            "transition_count": len(edges),
            "edges": edges,
            "states": states,
        })
        initial_state = edges[0]["from_states"][0]
        illegal.append({
            "case_id": "{0}:illegal:unknown-action".format(transition_object),
            "object_type": transition_object,
            "action": "__undefined_action__",
            "from_state": initial_state,
            "record": _transition_case_record(
                initial_state, {}, has_concurrency),
        })
        illegal.append({
            "case_id": "{0}:illegal:invalid-from".format(transition_object),
            "object_type": transition_object,
            "action": edges[0]["action"],
            "from_state": "__invalid_state__",
            "record": _transition_case_record(
                "__invalid_state__", {}, has_concurrency),
        })
    return {"machines": machines}, legal, illegal


def _read_effects(policy: Any) -> Dict[str, List[str]]:
    result: Dict[str, List[str]] = {}
    if isinstance(policy, dict):
        for kind in ("hidden", "readonly", "required"):
            values = policy.get(kind)
            if isinstance(values, (list, tuple)):
                result[kind] = [str(v) for v in values]
    else:
        for kind in ("hidden", "readonly", "required"):
            values = getattr(policy, kind, None)
            if isinstance(values, (list, tuple)):
                result[kind] = [str(v) for v in values]
    return result


def _pick_editable_field(raw: Dict[str, Any], readonly: List[str]) -> Optional[str]:
    readonly_set = set(readonly)
    skip_suffix = ("_at", "_by")
    candidates: List[str] = []
    for field in raw.get("fields") or []:
        if not isinstance(field, dict):
            continue
        field_id = str(field.get("id") or "")
        if not field_id or field_id in readonly_set:
            continue
        if field_id == "id" or field_id.endswith(skip_suffix):
            continue
        semantics = field.get("semantics") or {}
        if isinstance(semantics, dict):
            if semantics.get("immutable") or semantics.get("readonly_always"):
                continue
        ui = field.get("ui") or {}
        if isinstance(ui, dict) and ui.get("editable") is False:
            continue
        if field.get("computed"):
            continue
        candidates.append(field_id)
    if not candidates:
        return None
    return sorted(candidates)[0]


def _state_policy_matrix(raw: Dict[str, Any]) -> Dict[str, Dict[str, List[str]]]:
    """归一模型 → {state: {effect: [fields]}}（旧矩阵 + field_policies 列表形态统一口径）。"""
    from meta.core.field_policy_model import normalize_field_policies

    matrix: Dict[str, Dict[str, List[str]]] = {}
    for entry in normalize_field_policies(raw).entries:
        if not entry.tighten or not entry.when_states:
            continue
        for state in entry.when_states:
            bucket = matrix.setdefault(str(state), {})
            values = bucket.setdefault(entry.effect, [])
            for field_id in entry.fields:
                if field_id not in values:
                    values.append(field_id)
    return matrix


def _state_field_policy_cases(object_id: str, raw: Dict[str, Any]
                              ) -> List[Dict[str, Any]]:
    matrix = _state_policy_matrix(raw)
    cases: List[Dict[str, Any]] = []
    for state in sorted(matrix.keys(), key=str):
        effects = matrix[state]
        readonly = effects.get("readonly") or []
        editable = _pick_editable_field(raw, readonly)
        cases.append({
            "case_id": "{0}:state_field:{1}".format(object_id, state),
            "object_type": object_id,
            "state": str(state),
            "readonly_fields": readonly,
            "editable_field": editable,
        })
    return cases


def _deletion_case(object_id: str, raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    policy = raw.get("deletion_policy")
    if not isinstance(policy, dict):
        return None
    restrict_on = []
    for item in policy.get("restrict_on") or []:
        if not isinstance(item, dict):
            continue
        table = str(item.get("table") or "")
        fk = str(item.get("foreign_key") or "")
        if table and fk:
            restrict_on.append({"table": table, "foreign_key": fk,
                                "message": str(item.get("message") or "")})
    blocked = []
    for rule in restrict_on:
        blocked.append({
            "references": [
                {"table": rule["table"], "foreign_key": rule["foreign_key"],
                 "count": 1},
            ],
        })
    return {
        "case_id": "{0}:deletion".format(object_id),
        "object_type": object_id,
        "mode": str(policy.get("mode") or "restrict"),
        "cascade_delete": [str(t) for t in (policy.get("cascade_delete") or [])],
        "restrict_on": restrict_on,
        "unblocked": {"references": [], "deletable": not restrict_on},
        "blocked": blocked,
    }


def _render_pattern(pattern: str, date_text: str, seq: int,
                    field_values: Optional[Dict[str, Any]] = None) -> Optional[str]:
    from datetime import datetime

    try:
        dt = datetime.strptime(date_text, "%Y-%m-%d")
    except ValueError:
        return None
    field_values = field_values or {}

    def _replace(match):
        token = match.group(1)
        if token.startswith("DATE:"):
            fmt = token.split(":", 1)[1]
            mapping = {
                "yyyy": "%04d" % dt.year,
                "yy": "%02d" % (dt.year % 100),
                "mm": "%02d" % dt.month,
                "m": str(dt.month),
                "dd": "%02d" % dt.day,
                "d": str(dt.day),
            }
            return "".join(mapping.get(part, part) for part in
                           re.findall(r"yyyy|yy|mm|m|dd|d|[^a-zA-Z]+", fmt))
        if token.startswith("SEQ:"):
            try:
                width = int(token.split(":", 1)[1])
            except ValueError:
                width = 1
            return str(seq).zfill(width)
        if token == "SEQ":
            return str(seq)
        if token in field_values:
            return str(field_values[token])
        return None

    rendered = re.sub(r"\{([^{}]+)\}", lambda m: _replace(m) or m.group(0), pattern)
    if "{" in rendered or "}" in rendered:
        return None
    return rendered


def _numbering_config(raw: Dict[str, Any]) -> Dict[str, Any]:
    doc = raw.get("document") or {}
    seeds = (raw.get("seeds") or {}).get("numbering") or {}
    numbering = doc.get("numbering") or raw.get("numbering") or {}
    config: Dict[str, Any] = {}
    if isinstance(numbering, dict):
        config.update(numbering)
    if isinstance(seeds, dict):
        for key in ("code", "pattern", "date_field", "start_value",
                    "on_exhaust", "scope_fields"):
            if seeds.get(key) is not None and config.get(key) is None:
                config[key] = seeds[key]
    if doc.get("number_field"):
        config["no_field"] = doc["number_field"]
    if not config.get("date_field") and doc.get("business_date_field"):
        config["date_field"] = doc["business_date_field"]
    if config.get("start_value") is None:
        config["start_value"] = 1
    return config


def _numbering_case(object_id: str, raw: Dict[str, Any]
                    ) -> Optional[Dict[str, Any]]:
    config = _numbering_config(raw)
    pattern = config.get("pattern")
    if not pattern or not config.get("code"):
        return None
    date_field = str(config.get("date_field") or "")
    field_values = config.get("field_values") or {}
    expected = _render_pattern(pattern, REFERENCE_DATE,
                               int(config.get("start_value") or 1), field_values)
    if expected is None:
        return None
    jump_current = int(config.get("start_value") or 1) + 9
    jump_next = jump_current + 1
    expected_jump = _render_pattern(pattern, REFERENCE_DATE, jump_next,
                                    field_values)
    if expected_jump is None:
        return None
    return {
        "case_id": "{0}:numbering".format(object_id),
        "object_type": object_id,
        "config": config,
        "date_field": date_field,
        "field_values": field_values,
        "expected_sample": expected,
        "jump_current_value": jump_current,
        "expected_jump_sample": expected_jump,
        "expected_jump_next": jump_next,
    }


def _approval_case(object_id: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    approval = raw.get("approval")
    has_meta = isinstance(approval, dict) and bool(approval.get("table"))
    amount_fields = list((approval or {}).get("amount_fields") or []) \
        if isinstance(approval, dict) else []
    record: Dict[str, Any] = {"id": 1, "status": "draft"}
    for field in amount_fields:
        record[str(field)] = 50
    expected_amount = 50.0 if amount_fields else 0.0
    base_policy = {
        "id": 9001,
        "code": "GEN_POLICY",
        "scope_bo": object_id,
        "trigger_action": "submit",
        "status": "active",
        "priority": 0,
        "conditions": [],
        "steps": [
            {"stage_no": 1, "step_no": 1, "min_amount": None,
             "max_amount": None, "approver_type": "role",
             "approver_ref": "manager"},
        ],
    }
    unmatched_policy = dict(base_policy, id=9002, code="GEN_UNMATCHED", conditions=[
        {"field_id": "id", "operator": "eq", "value_number": -999},
    ])
    return {
        "case_id": "{0}:approval".format(object_id),
        "object_type": object_id,
        "has_approval_meta": has_meta,
        "approval_id": (approval or {}).get("id") if isinstance(approval, dict) else None,
        "amount_fields": amount_fields,
        "record": record,
        "expected_amount": expected_amount,
        "no_snapshot_reason": "no_policy_snapshot" if has_meta else "invalid_object",
        "matched_policy": base_policy if has_meta else None,
        "unmatched_policy": unmatched_policy if has_meta else None,
    }


def build_matrix(root: Path = ROOT) -> Dict[str, Any]:
    """构建测试矩阵（确定性：按对象 id 与 case_id 排序）。"""
    docs = load_tracked_schema_docs(root)
    index = _doc_index(docs)

    state_machines: List[Dict[str, Any]] = []
    transitions_legal: List[Dict[str, Any]] = []
    transitions_illegal: List[Dict[str, Any]] = []
    fields_cases: List[Dict[str, Any]] = []
    deletion_cases: List[Dict[str, Any]] = []
    numbering_cases: List[Dict[str, Any]] = []
    approval_cases: List[Dict[str, Any]] = []
    objects: List[Dict[str, Any]] = []

    for object_id in MAIN_DOMAIN_OBJECTS:
        raw = index.get(object_id)
        if not raw:
            continue
        machine_part, legal, illegal = _collect_transitions({object_id: raw})
        state_machines.extend(machine_part["machines"])
        transitions_legal.extend(legal)
        transitions_illegal.extend(illegal)
        fields_cases.extend(_state_field_policy_cases(object_id, raw))
        deletion = _deletion_case(object_id, raw)
        if deletion:
            deletion_cases.append(deletion)
        numbering = _numbering_case(object_id, raw)
        if numbering:
            numbering_cases.append(numbering)
        approval_cases.append(_approval_case(object_id, raw))

        objects.append({
            "object_id": object_id,
            "has_transitions": bool(raw.get("transitions")),
            "has_line_transitions": bool(raw.get("line_transitions")),
            "state_field_policy_states": sorted(
                _state_policy_matrix(raw).keys(), key=str),
            "has_deletion_policy": isinstance(raw.get("deletion_policy"), dict),
            "has_numbering": numbering is not None,
            "has_approval": bool(
                isinstance(raw.get("approval"), dict)
                and raw["approval"].get("table")),
        })

    transitions_legal.sort(key=lambda c: c["case_id"])
    transitions_illegal.sort(key=lambda c: c["case_id"])
    state_machines.sort(key=lambda m: (m["object_type"], m["parent_object"]))
    fields_cases.sort(key=lambda c: c["case_id"])
    deletion_cases.sort(key=lambda c: c["case_id"])
    numbering_cases.sort(key=lambda c: c["case_id"])
    approval_cases.sort(key=lambda c: c["case_id"])

    body: Dict[str, Any] = {
        "schema_version": 1,
        "generator": GENERATOR,
        "top_domain_objects": list(MAIN_DOMAIN_OBJECTS),
        "objects": objects,
        "summary": {
            "transition_objects": len(state_machines),
            "declared_transitions": sum(
                m["transition_count"] for m in state_machines),
            "legal_cases": len(transitions_legal),
            "illegal_cases": len(transitions_illegal),
            "state_field_policy_cases": len(fields_cases),
            "deletion_cases": len(deletion_cases),
            "numbering_cases": len(numbering_cases),
            "approval_cases": len(approval_cases),
        },
        "state_machines": state_machines,
        "cases": {
            "transitions_legal": transitions_legal,
            "transitions_illegal": transitions_illegal,
            "state_machines": state_machines,
            "state_field_policies": fields_cases,
            "deletion": deletion_cases,
            "numbering": numbering_cases,
            "approval": approval_cases,
        },
    }
    body["digest"] = _digest(body)
    return body


def render_matrix_json(matrix: Dict[str, Any]) -> str:
    return json.dumps(matrix, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def render_test_file(matrix: Dict[str, Any]) -> str:
    matrix_json = json.dumps(matrix, ensure_ascii=False, sort_keys=True)
    return (GENERATED_TEST_TEMPLATE
            .replace("%%GENERATOR%%", GENERATOR)
            .replace("%%DATE%%", REFERENCE_DATE)
            .replace("%%MATRIX_JSON%%", matrix_json))


def _write(matrix: Dict[str, Any]) -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_TEST.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(render_matrix_json(matrix), encoding="utf-8")
    OUT_TEST.write_text(render_test_file(matrix), encoding="utf-8")


def _check(matrix: Dict[str, Any]) -> List[str]:
    problems: List[str] = []
    expected_json = render_matrix_json(matrix)
    expected_test = render_test_file(matrix)
    if not OUT_JSON.exists():
        problems.append("缺少生成物：%s" % OUT_JSON.relative_to(ROOT))
    elif OUT_JSON.read_text(encoding="utf-8") != expected_json:
        problems.append("矩阵 JSON 已过期：%s" % OUT_JSON.relative_to(ROOT))
    if not OUT_TEST.exists():
        problems.append("缺少生成测试：%s" % OUT_TEST.relative_to(ROOT))
    elif OUT_TEST.read_text(encoding="utf-8") != expected_test:
        problems.append("生成测试已过期：%s" % OUT_TEST.relative_to(ROOT))
    return problems


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="规则测试矩阵生成/校验（B20）")
    parser.add_argument("--write", action="store_true", help="写入 JSON 与生成测试")
    parser.add_argument("--check", action="store_true", help="校验生成物是否最新")
    args = parser.parse_args(argv)
    if not args.write and not args.check:
        parser.print_help()
        return 2

    matrix = build_matrix()
    if args.write:
        _write(matrix)
        print("rule_test_matrix: wrote %s and %s (digest=%s)" % (
            OUT_JSON.relative_to(ROOT), OUT_TEST.relative_to(ROOT),
            matrix["digest"][:12]))
    if args.check:
        problems = _check(matrix)
        if problems:
            for problem in problems:
                print("ERROR: " + problem, file=sys.stderr)
            return 1
        print("rule_test_matrix: OK (digest=%s)" % matrix["digest"][:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
