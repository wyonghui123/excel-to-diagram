# -*- coding: utf-8 -*-
"""[DTBO §13.20.2 / P5 2026-12-27] `state_field_policies` → `field_policies` 迁移收口。

全量迁移完成后，本文件守卫两件事：
1. 旧容器 `state_field_policies` 不再出现在任何 schema，且基线为空（防回流）；
2. 迁移映射 `convert_state_field_policies` 保持「同一 (state, effect, field) 投影 +
   state_keys 不收缩」（`field_policy_engine._state_policy` 依赖 state_keys 兜底判定）。
"""
from __future__ import annotations

import copy
from pathlib import Path

from meta.core import yaml_compat as yaml
from meta.core.field_policy_model import normalize_field_policies
from meta.tools.migrate_field_policy_containers import convert_state_field_policies

ROOT = Path(__file__).resolve().parents[3]
SCHEMAS_DIR = ROOT / "meta" / "schemas"
BASELINE = ROOT / "meta" / "config" / "meta_model_baselines.yaml"


def _projects(policy_set):
    """归一模型 → 可比对的投影集合（状态矩阵形态：state → effect → 字段）。"""
    result = {}
    for entry in policy_set.entries:
        if not entry.tighten or not entry.when_states:
            continue
        for state in entry.when_states:
            bucket = result.setdefault(state, {})
            for field in entry.fields:
                bucket.setdefault(entry.effect, []).append(field)
    return {state: {eff: tuple(sorted(fields)) for eff, fields in effs.items()}
            for state, effs in result.items()}


def _legacy_files():
    raw = yaml.safe_load(BASELINE.read_text(encoding="utf-8")) or {}
    return list((raw.get("meta_legacy_containers") or {}).get("state_field_policies") or ())


def _migrate_doc(raw):
    migrated = copy.deepcopy(raw)
    sfp = migrated.pop("state_field_policies") or {}
    migrated["field_policies"] = convert_state_field_policies(str(raw.get("id") or ""), sfp)
    return migrated


def test_no_legacy_state_field_policies_container_remains():
    """全量迁移收口：基线清空 + 任何 schema 不得再出现旧容器。"""
    assert _legacy_files() == [], "迁移完成后 meta_legacy_containers.state_field_policies 应为空"
    offenders = []
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict) and "state_field_policies" in raw:
            offenders.append(path.name)
    assert offenders == [], "旧容器 state_field_policies 残留：%s" % offenders


def test_converter_preserves_state_effect_projection():
    """迁移映射等价性（夹具覆盖单/多 effect、显式 id、state_keys 不收缩）。"""
    fixture = {
        "id": "sample_order",
        "states": [{"code": "draft"}, {"code": "posted"}],
        "fields": [{"id": "code"}, {"id": "remark"}, {"id": "amount"}],
        "state_field_policies": {
            "draft": {"id": "sample_draft", "readonly": ["code"], "hidden": ["amount"]},
            "posted": {"id": "sample_posted", "readonly": ["code", "remark"]},
        },
    }
    before = normalize_field_policies(fixture)
    after = normalize_field_policies(_migrate_doc(fixture))
    assert _projects(before) == _projects(after)
    assert set(before.state_keys) <= set(after.state_keys)


#: P5 首批试点迁移的 schema（已从 meta_legacy_containers 基线移除）
MIGRATED_PILOT = ("contract_template.yaml", "contract_template_version.yaml")


def test_migrated_schema_has_only_inline_policies():
    """已迁移的 schema 必须无旧容器，且为 field_policies 列表形态。"""
    for name in MIGRATED_PILOT:
        raw = yaml.safe_load((SCHEMAS_DIR / name).read_text(encoding="utf-8")) or {}
        assert not raw.get("state_field_policies"), name
        assert isinstance(raw.get("field_policies"), list) and raw["field_policies"], name
        for entry in raw["field_policies"]:
            assert entry.get("effect") in ("hidden", "readonly", "required"), (name, entry)
            assert entry.get("when", {}).get("state"), (name, entry)
