# -*- coding: utf-8 -*-
"""[DTBO §13.20.2 / P5 2026-12-27] `state_field_policies` → `field_policies` 迁移等价性。

对全部旧容器 schema 做「迁移前 vs 迁移后」归一模型对比：
同一 (state, effect, field) 投影、同一 allow_override / tighten 语义必须完全一致，
且 state_keys 不收缩（`field_policy_engine._state_policy` 依赖 state_keys 做兜底判定）。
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


def test_migration_is_semantically_equivalent_for_all_legacy_schemas():
    files = _legacy_files()
    assert files, "基线 meta_legacy_containers.state_field_policies 不可为空"
    checked = 0
    for name in files:
        path = SCHEMAS_DIR / name
        if not path.exists():
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        # 已迁移的 schema 不再有旧块，跳过（其等价性由迁移时本测试保证）
        if not isinstance(raw.get("state_field_policies"), dict):
            continue
        before = normalize_field_policies(raw)
        after = normalize_field_policies(_migrate_doc(raw))
        assert _projects(before) == _projects(after), name
        assert set(before.state_keys) <= set(after.state_keys), name
        checked += 1
    assert checked > 0, "未找到可校验的旧容器 schema（基线可能已全部迁移）"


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
