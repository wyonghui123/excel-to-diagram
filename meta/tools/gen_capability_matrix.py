# -*- coding: utf-8 -*-
"""生成 archetype × capability 矩阵（Spec §12.4 R27 + 能力基线审计）。

产物：`meta/generated/bo_capability_matrix.yaml`

约定：
- **只读生成物，不是判定源**。运行期判定仍走 yaml_loader / 对象自身的显式声明；
  本文件只用于「哪些对象缺哪项能力」的可视化与缺口审计。
- `version` = 内容哈希前 12 位（受控枚举 + 别名 + archetype 映射 + 能力判定规则
  + 对象/能力结果 + 基线合规结果）；内容不变则哈希不变，可与磁盘产物直接比对。
- 能力判定读取对象全部声明来源：顶层旧键（numbering / states / doc_effect /
  revision_policy）+ 新声明语法（document.numbering / state_field / posting_state /
  version_field / reversal_profile、transitions、rules[type=state_transition]）。
- `reversible` 为派生能力（Spec 2026-11-18 §3.5.3）：posting + 已注册 doc_flow +
  原单引用/唯一业务键 三者齐备才算可逆。
- 能力基线见 `meta/config/bo_capability_baseline.yaml`（required / expected /
  optional / not_applicable + 逐对象 waivers）；`gaps` 只列 required/expected 的
  未豁免缺口；`not_applicable` 只列对象级特例，archetype 级不适用见
  `baseline_not_applicable`。
- `--check`：产物与磁盘不一致、存在未知 archetype、基线配置非法/缺失、waiver
  过期，或存在未豁免 required 缺口（仅 `--strict`）时退出 1。

用法：
    python -m meta.tools.gen_capability_matrix            # 重新生成
    python -m meta.tools.gen_capability_matrix --check    # 只校验
    python -m meta.tools.gen_capability_matrix --check --strict
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 静音 yaml_loader 的逐文件 Loaded 输出（约 150 行），只影响本次进程
os.environ.setdefault("TEST_ENTRY", "1")

from meta.core import yaml_compat as yaml  # noqa: E402
import yaml as _pyyaml  # noqa: E402  # yaml_compat 只提供 safe_load，写盘用 PyYAML
from meta.core import doc_flow_schema  # noqa: E402
from meta.core.models_enums import (  # noqa: E402
    ARCHETYPE_TO_BO_CATEGORY,
    SEMANTICS_CATEGORY_ALIASES,
    ObjectSemanticsCategory,
)
from meta.core.yaml_loader import load_yaml_file  # noqa: E402

SCHEMAS_DIR = ROOT / "meta" / "schemas"
OUT_PATH = ROOT / "meta" / "generated" / "bo_capability_matrix.yaml"
BASELINE_PATH = ROOT / "meta" / "config" / "bo_capability_baseline.yaml"

BASELINE_LEVELS = ("required", "expected", "optional", "not_applicable")

#: 能力名 → 判定规则说明（写进产物，变更即改哈希）
CAPABILITIES = {
    "audit": "audit.enabled（缺省 true = 平台基线审计）",
    "numbering": "顶层 numbering 非空，或 document.numbering 非空",
    "state_machine": "requires_state_machine / states / transitions / "
                     "rules[type=state_transition] / document.state_field 任一已声明",
    "posting": "doc_effect 非空，或 document.posting_state 已声明",
    "reversible": "派生：posting 已启用且可冲销（doc_effect.reversal 非空或 "
                  "document.posting_state 已声明）+ doc_flow 已注册（自身/line_object 池）+ "
                  "原单引用或唯一业务键（document.number_field / unique 字段 / 引用字段）",
    "soft_delete": "deletion_policy.soft_delete.enabled（平台当前未消费该声明，"
                   "基线统一 not_applicable）",
    "revision": "revision_policy 已声明，或 document.version_field 显式声明",
}

#: 能力 → 对象 id → 理由：语义上「不适用」，不计入缺口。
#: 必须落到单对象判定，不做 archetype 级白名单 —— 同一 archetype 内既有确需该能力的对象，
#: 也有台账行对象（过账由父单据的 doc_effect 真实执行，自身不该有 posting）。
NOT_APPLICABLE = {
    "posting": {
        "inventory_transaction": "库存台账行：过账由 inventory_adjustment / receipt / shipment 的 doc_effect 执行",
        "serial_transaction": "序列号台账行：过账随父单据执行",
        "hu_transaction": "包装单元台账行：过账随父单据执行",
    },
}

#: 原单引用字段名特征（reversible 的 origin_ref 判定）
_ORIGIN_REF_RE = re.compile(
    r"(^|_)(reversal_of|reversed_from|original|origin|source)(_|$).*_id$"
    r"|^reversal_of(_id)?$|^reversed_from(_id)?$"
)


def _soft_delete_enabled(policy) -> bool:
    """deletion_policy.soft_delete 兼容 dataclass 与原始 dict 两种形态。"""
    if policy is None:
        return False
    soft = getattr(policy, "soft_delete", None)
    if soft is None and isinstance(policy, dict):
        soft = policy.get("soft_delete")
    if soft is None:
        return False
    if isinstance(soft, dict):
        return bool(soft.get("enabled", False))
    return bool(getattr(soft, "enabled", False))


def _load_baseline_config():
    """读取能力基线与豁免配置（缺失时返回空配置，由校验报错）。"""
    if not BASELINE_PATH.exists():
        return {"baseline": {}, "waivers": {}, "not_applicable_objects": {},
                "service_managed_exceptions": {}}
    data = _pyyaml.safe_load(BASELINE_PATH.read_text(encoding="utf-8")) or {}
    return {
        "baseline": data.get("capability_baseline") or {},
        "waivers": data.get("waivers") or {},
        "not_applicable_objects": data.get("not_applicable_objects") or {},
        "service_managed_exceptions": data.get("service_managed_exceptions") or {},
    }


def _document_raw(raw) -> dict:
    doc = raw.get("document")
    return doc if isinstance(doc, dict) else {}


def _rule_types(obj):
    out = []
    for rule in (getattr(obj, "rules", None) or []):
        rule_type = getattr(rule, "type", None)
        out.append(getattr(rule_type, "value", rule_type))
    return out


def _capability_state(obj, raw, cap):
    """返回 (enabled, declared_in)：enabled 取装载后对象属性，declared_in 取原始声明位置。"""
    doc = getattr(obj, "document_profile", None)
    doc_raw = _document_raw(raw)

    if cap == "audit":
        declared = ["audit"] if "audit" in raw else []
        return bool(getattr(getattr(obj, "audit", None), "enabled", False)), declared

    if cap == "numbering":
        declared = []
        if raw.get("numbering"):
            declared.append("numbering")
        if doc_raw.get("numbering"):
            declared.append("document.numbering")
        enabled = bool(getattr(obj, "numbering", None)) or bool(
            getattr(doc, "numbering", None) if doc else None)
        return enabled, declared

    if cap == "state_machine":
        declared = []
        if raw.get("requires_state_machine"):
            declared.append("requires_state_machine")
        if raw.get("states"):
            declared.append("states")
        if raw.get("transitions"):
            declared.append("transitions")
        has_state_rule = "state_transition" in _rule_types(obj)
        if has_state_rule:
            declared.append("rules.state_transition")
        if doc_raw.get("state_field"):
            declared.append("document.state_field")
        enabled = bool(
            getattr(obj, "state_machine_required", False)
            or getattr(obj, "states", None)
            or getattr(obj, "transitions", None)
            or has_state_rule
            or (doc and getattr(doc, "state_field", None))
        )
        return enabled, declared

    if cap == "posting":
        declared = []
        if raw.get("doc_effect"):
            declared.append("doc_effect")
        if doc_raw.get("posting_state"):
            declared.append("document.posting_state")
        enabled = bool(getattr(obj, "doc_effect", None)) or bool(
            doc and getattr(doc, "posting_state", None))
        return enabled, declared

    if cap == "soft_delete":
        declared = []
        deletion_policy = raw.get("deletion_policy")
        if isinstance(deletion_policy, dict) and "soft_delete" in deletion_policy:
            declared.append("deletion_policy.soft_delete")
        enabled = _soft_delete_enabled(getattr(obj, "deletion_policy", None))
        return enabled, declared

    if cap == "revision":
        declared = []
        if "revision_policy" in raw and raw.get("revision_policy") is not None:
            declared.append("revision_policy")
        if doc_raw.get("version_field"):
            declared.append("document.version_field")
        enabled = getattr(obj, "revision_policy", None) is not None or bool(
            doc_raw.get("version_field"))
        return enabled, declared

    raise KeyError(cap)


def _has_doc_flow_pools(raw) -> bool:
    doc_flow = raw.get("doc_flow")
    return isinstance(doc_flow, dict) and bool(doc_flow.get("pools"))


def _doc_flow_state(obj, raw, raw_by_id, default_pools):
    """doc_flow 是否已注册：自身 pools / line_object 的 pools 或默认池表。"""
    if _has_doc_flow_pools(raw):
        return True, "doc_flow.pools"
    doc = getattr(obj, "document_profile", None)
    line_object = (getattr(doc, "line_object", "") if doc else "") or ""
    if line_object:
        line_raw = raw_by_id.get(line_object)
        if line_raw and _has_doc_flow_pools(line_raw):
            return True, "line_object:%s.doc_flow.pools" % line_object
        if line_object in default_pools:
            return True, "line_object:%s.default_pools" % line_object
    if obj.id in default_pools:
        return True, "default_pools"
    return False, ""


def _origin_ref_state(obj, raw):
    """原单引用/唯一业务键：document.number_field / unique 字段 / 引用字段。"""
    doc = getattr(obj, "document_profile", None)
    if doc and getattr(doc, "number_field", None):
        return True, "document.number_field"
    for field in (raw.get("fields") or []):
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or field.get("id") or "")
        if field.get("unique"):
            return True, "field.unique"
        if _ORIGIN_REF_RE.search(name):
            return True, "field.origin_ref"
    if raw.get("unique_constraints"):
        return True, "unique_constraints"
    return False, ""


def _reversal_capable(obj, raw) -> bool:
    """posting 是否具备独立红字/冲销：doc_effect.reversal 非空为真，或声明了 posting_state。"""
    doc_effect = raw.get("doc_effect")
    if isinstance(doc_effect, dict):
        reversal = doc_effect.get("reversal")
        if isinstance(reversal, dict) and reversal:
            return True
        if reversal is True:
            return True
    doc = getattr(obj, "document_profile", None)
    return bool(doc and getattr(doc, "posting_state", None))


def _reversible_state(obj, raw, raw_by_id, default_pools):
    """派生能力 reversible：posting（且可冲销）+ doc_flow + origin_ref 三者齐备。"""
    posting_ok = bool(getattr(obj, "doc_effect", None)) or bool(
        getattr(getattr(obj, "document_profile", None), "posting_state", None))
    reversal_ok = _reversal_capable(obj, raw)
    doc_flow_ok, doc_flow_src = _doc_flow_state(obj, raw, raw_by_id, default_pools)
    origin_ok, origin_src = _origin_ref_state(obj, raw)
    satisfied = []
    missing = []
    if posting_ok and reversal_ok:
        satisfied.append("posting")
    else:
        if posting_ok:
            missing.append("posting.reversal")
        else:
            missing.append("posting")
    if doc_flow_ok:
        satisfied.append(doc_flow_src)
    else:
        missing.append("doc_flow")
    if origin_ok:
        satisfied.append(origin_src)
    else:
        missing.append("origin_ref_or_unique_key")
    return posting_ok and reversal_ok and doc_flow_ok and origin_ok, satisfied, missing


def _collect():
    """扫描 meta/schemas 下的对象 YAML，返回 (按 archetype 分组的记录, 未分类, 错误, 扫描数)。"""
    grouped = {}
    unclassified = []
    errors = []
    scanned = 0

    raws = []
    raw_by_id = {}
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            errors.append({"file": path.name, "error": "raw-yaml: %s" % exc})
            continue
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        raws.append((path, raw))
        raw_by_id[raw.get("id")] = raw

    default_pools = getattr(doc_flow_schema, "_DEFAULT_POOLS_BY_SOURCE_BO", {})

    for path, raw in raws:
        try:
            obj = load_yaml_file(str(path))
        except Exception as exc:  # noqa: BLE001
            errors.append({"file": path.name, "error": "load: %s" % exc})
            continue
        if obj is None:
            continue

        scanned += 1
        archetype = getattr(getattr(obj, "semantics", None), "category", "") or ""
        explicit = raw.get("bo_category")
        if explicit:
            bo_source = "override"
        elif archetype:
            bo_source = "template"
        else:
            bo_source = "absent"

        caps = {}
        for cap in CAPABILITIES:
            if cap == "reversible":
                enabled, satisfied, missing = _reversible_state(
                    obj, raw, raw_by_id, default_pools)
                entry = {"enabled": enabled, "source": "derived"}
                if satisfied:
                    entry["declared_in"] = satisfied
                if missing:
                    entry["missing_prerequisites"] = missing
                caps[cap] = entry
                continue
            enabled, declared = _capability_state(obj, raw, cap)
            if declared:
                source = "declared"
            elif enabled:
                source = "default"
            else:
                source = "absent"
            entry = {"enabled": enabled, "source": source}
            if declared:
                entry["declared_in"] = declared
            caps[cap] = entry

        record = {
            "id": obj.id,
            "file": path.name,
            "bo_category": getattr(getattr(obj, "bo_category", None), "value", None),
            "bo_category_source": bo_source,
            "capabilities": caps,
        }
        if archetype:
            grouped.setdefault(archetype, []).append(record)
        else:
            unclassified.append(record)

    return grouped, unclassified, errors, scanned


def _rollup(per_capability):
    total = sum(v["total"] for v in per_capability.values())
    met = sum(v["met"] for v in per_capability.values())
    service_managed = sum(v.get("service_managed", 0) for v in per_capability.values())
    waived = sum(v["waived"] for v in per_capability.values())
    missing = sum(len(v.get("missing", [])) for v in per_capability.values())
    satisfied = met + service_managed
    return {
        "total": total,
        "met": met,
        "service_managed": service_managed,
        "waived": waived,
        "missing": missing,
        "coverage": "%d/%d" % (satisfied, total) if total else "n/a",
    }


def _build_payload(grouped, unclassified, errors, scanned):
    config = _load_baseline_config()
    baseline_cfg = config["baseline"]
    waivers_cfg = config["waivers"]
    na_cfg = config["not_applicable_objects"]
    service_cfg = config["service_managed_exceptions"]

    archetypes = {}
    total_required = {}
    total_expected = {}
    required_gaps = {}
    used_waivers = {}

    for archetype in sorted(grouped):
        records = sorted(grouped[archetype], key=lambda r: r["id"])
        total = len(records)
        caps = {}
        for cap in CAPABILITIES:
            enabled = sum(1 for r in records if r["capabilities"][cap]["enabled"])
            declared = sum(1 for r in records
                           if r["capabilities"][cap].get("source") == "declared")
            caps[cap] = {
                "enabled": enabled,
                "declared": declared,
                "total": total,
                "coverage": "%d/%d" % (enabled, total),
            }

        baseline = baseline_cfg.get(archetype) or {}
        baseline_not_applicable = [
            cap for cap in CAPABILITIES if baseline.get(cap) == "not_applicable"]

        # 对象级语义不适用：常量特例 + 基线配置 not_applicable_objects
        not_applicable = {}
        for cap in CAPABILITIES:
            merged = {**NOT_APPLICABLE.get(cap, {})}
            for r in records:
                reason = (na_cfg.get(r["id"]) or {}).get(cap)
                if reason:
                    merged[r["id"]] = reason
            na_ids = {r["id"]: merged[r["id"]] for r in records if r["id"] in merged}
            if na_ids:
                not_applicable[cap] = na_ids

        compliance = {"levels": {cap: baseline.get(cap, "optional") for cap in CAPABILITIES}}
        gaps = {}
        for level in ("required", "expected"):
            per = {}
            for cap in CAPABILITIES:
                if baseline.get(cap) != level:
                    continue
                na_map = not_applicable.get(cap, {})
                eligible = [r for r in records if r["id"] not in na_map]
                met = sum(1 for r in eligible if r["capabilities"][cap]["enabled"])
                waived_ids = []
                service_ids = []
                missing = []
                for r in eligible:
                    if r["capabilities"][cap]["enabled"]:
                        continue
                    reason = (waivers_cfg.get(r["id"]) or {}).get(cap)
                    if reason:
                        waived_ids.append(r["id"])
                        used_waivers.setdefault(r["id"], {})[cap] = reason
                    elif (service_cfg.get(r["id"]) or {}).get(cap):
                        service_ids.append(r["id"])
                    else:
                        missing.append(r["id"])
                satisfied = met + len(service_ids)
                entry = {
                    "total": len(eligible),
                    "met": met,
                    "service_managed": len(service_ids),
                    "waived": len(waived_ids),
                    "coverage": "%d/%d" % (satisfied, len(eligible)),
                }
                if service_ids:
                    entry["service_managed_objects"] = service_ids
                if waived_ids:
                    entry["waived_objects"] = waived_ids
                if missing:
                    entry["missing"] = missing
                per[cap] = entry
                if missing:
                    gaps[cap] = list(missing)
                    if level == "required":
                        for object_id in missing:
                            required_gaps.setdefault(object_id, []).append(cap)
            compliance[level] = per
            summary = _rollup(per)
            compliance["%s_summary" % level] = summary
            acc = total_required if level == "required" else total_expected
            for key in ("total", "met", "service_managed", "waived", "missing"):
                acc[key] = acc.get(key, 0) + summary[key]

        bo_categories = {}
        for r in records:
            key = r["bo_category"] or "absent"
            bo_categories[key] = bo_categories.get(key, 0) + 1

        records_by_id = {r["id"]: r for r in records}
        # gap_details 需要完整记录，回填到前面构建的 gaps 详情
        arc_gap_details = {}
        for cap, ids in gaps.items():
            arc_gap_details[cap] = {
                oid: (list(records_by_id[oid]["capabilities"][cap].get(
                    "missing_prerequisites") or []) or ["not_declared"])
                for oid in ids
            }

        archetypes[archetype] = {
            "bo_category": (
                ARCHETYPE_TO_BO_CATEGORY[ObjectSemanticsCategory(archetype)].value
                if archetype in {c.value for c in ObjectSemanticsCategory}
                else None
            ),
            "bo_category_breakdown": bo_categories,
            "objects": [r["id"] for r in records],
            "capabilities": caps,
            "baseline": baseline,
            "baseline_not_applicable": baseline_not_applicable,
            "baseline_compliance": compliance,
            "gaps": gaps,
            "gap_details": arc_gap_details,
            "not_applicable": not_applicable,
            "waivers": {r["id"]: waivers_cfg[r["id"]] for r in records
                        if r["id"] in waivers_cfg},
        }

    for acc in (total_required, total_expected):
        satisfied = acc.get("met", 0) + acc.get("service_managed", 0)
        acc["coverage"] = ("%d/%d" % (satisfied, acc["total"])
                           if acc.get("total") else "n/a")

    return {
        "version": _content_hash(archetypes, unclassified),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scan": {
            "schemas_dir": "meta/schemas",
            "yaml_scanned": scanned,
            "classified": sum(len(v) for v in grouped.values()),
            "unclassified": len(unclassified),
            "errors": len(errors),
            "basis": "装载后对象属性 + 原始声明位置；不读 category_config 模板（避免隐式能力扩散）",
        },
        "capability_rules": CAPABILITIES,
        "baseline_config": "meta/config/bo_capability_baseline.yaml",
        "baseline_summary": {
            "required": total_required,
            "expected": total_expected,
            "required_gaps": {k: sorted(v) for k, v in sorted(required_gaps.items())},
            "waived_objects": {k: sorted(v) for k, v in sorted(used_waivers.items())},
            "service_managed_exceptions": config["service_managed_exceptions"],
        },
        "archetypes": archetypes,
        "unclassified_objects": sorted(r["id"] for r in unclassified),
        "errors": errors,
    }


def _content_hash(archetypes, unclassified) -> str:
    """内容哈希：枚举 + 别名 + 映射 + 判定规则 + 对象/能力/基线合规结果。"""
    basis = {
        "enum": [c.value for c in ObjectSemanticsCategory],
        "aliases": {k: v.value for k, v in SEMANTICS_CATEGORY_ALIASES.items()},
        "archetype_map": {k.value: v.value for k, v in ARCHETYPE_TO_BO_CATEGORY.items()},
        "capabilities": CAPABILITIES,
        "archetypes": archetypes,
        "unclassified": sorted(r["id"] for r in unclassified),
    }
    blob = json.dumps(basis, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _validate_baseline_config(grouped, config):
    """校验基线配置：未知 archetype/能力/级别、缺项、waiver 指向与理由。"""
    problems = []
    baseline = config["baseline"]
    waivers = config["waivers"]
    valid_arch = {c.value for c in ObjectSemanticsCategory}
    scanned_ids = {r["id"]: arch for arch, recs in grouped.items() for r in recs}

    for arch, levels in sorted(baseline.items()):
        if arch not in valid_arch:
            problems.append("baseline 未知 archetype：%s" % arch)
        if not isinstance(levels, dict):
            problems.append("baseline.%s 必须是映射" % arch)
            continue
        for cap, level in sorted(levels.items()):
            if cap not in CAPABILITIES:
                problems.append("baseline.%s 未知能力：%s" % (arch, cap))
            elif level not in BASELINE_LEVELS:
                problems.append("baseline.%s.%s 非法级别：%s" % (arch, cap, level))
        missing_caps = [cap for cap in CAPABILITIES if cap not in levels]
        if missing_caps:
            problems.append("baseline.%s 缺少能力：%s" % (arch, ", ".join(missing_caps)))

    for arch in sorted(set(grouped) - set(baseline)):
        problems.append("archetype 缺少基线：%s" % arch)

    for object_id, caps in sorted(waivers.items()):
        if object_id not in scanned_ids:
            problems.append("waiver 指向不存在的对象：%s" % object_id)
            continue
        if not isinstance(caps, dict):
            problems.append("waiver.%s 必须是映射" % object_id)
            continue
        for cap, reason in sorted(caps.items()):
            if cap not in CAPABILITIES:
                problems.append("waiver.%s 未知能力：%s" % (object_id, cap))
            elif not isinstance(reason, str) or not reason.strip():
                problems.append("waiver.%s.%s 缺少理由" % (object_id, cap))

    for object_id, caps in sorted(config["not_applicable_objects"].items()):
        if object_id not in scanned_ids:
            problems.append("not_applicable_objects 指向不存在的对象：%s" % object_id)
            continue
        if not isinstance(caps, dict):
            problems.append("not_applicable_objects.%s 必须是映射" % object_id)
            continue
        record = next((r for recs in grouped.values() for r in recs
                       if r["id"] == object_id), None)
        for cap, reason in sorted(caps.items()):
            if cap not in CAPABILITIES:
                problems.append("not_applicable_objects.%s 未知能力：%s" % (object_id, cap))
                continue
            if not isinstance(reason, str) or not reason.strip():
                problems.append("not_applicable_objects.%s.%s 缺少理由" % (object_id, cap))
            if record and record["capabilities"][cap]["enabled"]:
                problems.append("not_applicable_objects 已具备能力：%s.%s" % (object_id, cap))

    for object_id, caps in sorted(config["service_managed_exceptions"].items()):
        if object_id not in scanned_ids:
            problems.append("service_managed_exceptions 指向不存在的对象：%s" % object_id)
            continue
        if not isinstance(caps, dict):
            problems.append("service_managed_exceptions.%s 必须是映射" % object_id)
            continue
        for cap, reason in sorted(caps.items()):
            if cap not in CAPABILITIES:
                problems.append("service_managed_exceptions.%s 未知能力：%s" % (object_id, cap))
            if not isinstance(reason, str) or not reason.strip():
                problems.append("service_managed_exceptions.%s.%s 缺少理由" % (object_id, cap))

    # 过期 waiver：对象已具备该能力（能力已补齐，waiver 应删除）
    for object_id, caps in sorted(waivers.items()):
        if not isinstance(caps, dict):
            continue
        record = next((r for recs in grouped.values() for r in recs
                       if r["id"] == object_id), None)
        if record is None:
            continue
        for cap in sorted(caps):
            if cap in CAPABILITIES and record["capabilities"][cap]["enabled"]:
                problems.append("waiver 已过期（对象已具备能力）：%s.%s" % (object_id, cap))

    return problems


def _render(payload) -> str:
    header = (
        "# 由 meta/tools/gen_capability_matrix.py 生成，请勿手工编辑（Spec §12.4 R27）。\n"
        "# 只读生成物，不是运行期判定源；重新生成请执行 --check 之外的默认模式。\n"
        "# 能力基线：meta/config/bo_capability_baseline.yaml；gaps 仅列 required/expected 未豁免缺口。\n"
    )
    return header + _pyyaml.safe_dump(payload, allow_unicode=True, sort_keys=False)


def _without_timestamp(text: str) -> str:
    """剔除易变的时间戳行，用于 --check 的稳定比对（version 已覆盖内容变化）。"""
    return "\n".join(line for line in text.splitlines()
                     if not line.startswith("generated_at:"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="只校验产物与基线配置，不一致退出 1")
    parser.add_argument("--strict", action="store_true",
                        help="与 --check 合用：存在未豁免 required 缺口时退出 1")
    args = parser.parse_args()

    grouped, unclassified, errors, scanned = _collect()
    payload = _build_payload(grouped, unclassified, errors, scanned)
    text = _render(payload)
    config = _load_baseline_config()

    unknown = sorted(k for k in grouped if k not in {c.value for c in ObjectSemanticsCategory})
    config_problems = _validate_baseline_config(grouped, config)

    if args.check:
        exists = OUT_PATH.exists()
        current = (OUT_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
                   if exists else "")
        problems = []
        if not exists:
            problems.append("产物不存在：%s" % OUT_PATH)
        elif _without_timestamp(current) != _without_timestamp(text):
            problems.append("产物与当前 schema 不一致，请重新生成")
        if unknown:
            problems.append("未知 semantics.category：%s" % ", ".join(unknown))
        if errors:
            problems.append("装载失败 %d 个：%s" % (
                len(errors), ", ".join(e["file"] for e in errors)))
        problems.extend(config_problems)
        if args.strict and payload["baseline_summary"]["required_gaps"]:
            problems.append("存在未豁免 required 缺口：%s" % json.dumps(
                payload["baseline_summary"]["required_gaps"], ensure_ascii=False))
        for item in problems:
            print("[FAIL] %s" % item)
        if problems:
            return 1
        summary = payload["baseline_summary"]
        print("[OK] capability matrix 一致（version=%s，required=%s，expected=%s）" % (
            payload["version"], summary["required"]["coverage"],
            summary["expected"]["coverage"]))
        return 0

    if config_problems:
        for item in config_problems:
            print("[FAIL] %s" % item)
        return 1

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    # 固定 LF：避免 Windows 文本模式写出 CRLF，导致 --check 与 git diff 噪音
    with open(OUT_PATH, "w", encoding="utf-8", newline="\n") as fp:
        fp.write(text)
    summary = payload["baseline_summary"]
    print("[OK] 生成 %s（version=%s，对象 %d 个，archetype %d 类，未分类 %d 个，"
          "required=%s，expected=%s）" % (
              OUT_PATH, payload["version"], payload["scan"]["classified"],
              len(payload["archetypes"]), payload["scan"]["unclassified"],
              summary["required"]["coverage"], summary["expected"]["coverage"]))
    if unknown:
        print("[WARN] 未知 semantics.category：%s" % ", ".join(unknown))
    if errors:
        print("[WARN] 装载失败 %d 个：%s" % (
            len(errors), ", ".join(e["file"] for e in errors)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
