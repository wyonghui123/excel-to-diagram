"""[B19 2026-12-16] 规则编目生成与变更治理守卫。

口径（spec §7 B19）：
  · 编目 = 规则 ID 声明（`meta/core/rule_ids.py`）+ 执行矩阵四态 + 影响消费点/测试
    + 最近变更来源（schema 文件最近一次 git 提交）；
  · 每条规则记录：稳定 ID、对象、kind、所属域（`domain_ratchet.classify_domain`）、
    层级（`L1_platform_schema`，平台 YAML 声明层）、来源 YAML + path、声明指纹
    （块级规范化 JSON 的 SHA-256）、摘要、消费者、相关测试、最近变更来源；
  · 规则声明（增/删/改任何规则块）与编目基线指纹不一致时，必须在
    `meta/config/rule_change_reports.json` 登记影响面报告（batch/commit/owner/rules/impact），
    否则变更影响面守卫失败（允许环境变量 `RULE_CHANGE_IMPACT_EXEMPT` 显式豁免）；
  · 产物为生成物（禁止手改），纳入 `--check` 与守卫测试。

用法：
    python -m meta.tools.rule_catalog --write
    python -m meta.tools.rule_catalog --check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.rule_ids import collect_rule_entries
from meta.tools import rule_execution_matrix as rem
from meta.tools.domain_ratchet import classify_domain

ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = ROOT / "meta" / "generated" / "rule_catalog.json"
REPORTS_PATH = ROOT / "meta" / "config" / "rule_change_reports.json"
SNAPSHOT_PATH = ROOT / "meta" / "schemas" / ".rule_ids_snapshot.json"

GENERATED_BY = "meta/tools/rule_catalog.py"
LAYER_PLATFORM = "L1_platform_schema"
ENV_EXEMPT = "RULE_CHANGE_IMPACT_EXEMPT"

_LIST_PATH_RE = re.compile(
    r"^(rules|actions|validations|validation_guards|field_policies|field_freezes)\[(\d+)\]$")
_SFP_PATH_RE = re.compile(r"^state_field_policies\[(.+)\]$")
_SKIP_SUMMARY_KEYS = frozenset({"id", "previous_ids", "ui_hints"})


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def resolve_block(raw: Any, path: str) -> Any:
    """按 rule_ids 的 path 语法定位规则声明块。"""
    if not isinstance(raw, dict):
        return None
    match = _LIST_PATH_RE.match(path)
    if match:
        items = raw.get(match.group(1))
        index = int(match.group(2))
        if isinstance(items, list) and 0 <= index < len(items):
            return items[index]
        return None
    match = _SFP_PATH_RE.match(path)
    if match:
        policies = raw.get("state_field_policies")
        if isinstance(policies, dict):
            return policies.get(match.group(1))
        return None
    if path == "document.numbering":
        document = raw.get("document")
        return document.get("numbering") if isinstance(document, dict) else None
    return raw.get(path)


def fingerprint_block(block: Any) -> str:
    """规则声明块的稳定指纹：规范化 JSON 的 SHA-256。"""
    return hashlib.sha256(canonical_json(block).encode("utf-8")).hexdigest()


def _truncate(value: str, limit: int) -> str:
    text = value.strip()
    return text if len(text) <= limit else text[:limit - 3] + "..."


def summarize_block(block: Any, max_keys: int = 18) -> Dict[str, Any]:
    """提取声明块的标量/短列表摘要，保证编目可读且确定性。"""
    if not isinstance(block, dict):
        return {}
    summary: Dict[str, Any] = {}
    for key in block:
        if len(summary) >= max_keys:
            break
        if key in _SKIP_SUMMARY_KEYS:
            continue
        value = block[key]
        if isinstance(value, bool):
            summary[key] = value
        elif isinstance(value, (int, float)):
            summary[key] = value
        elif isinstance(value, str):
            summary[key] = _truncate(value, 160)
        elif (isinstance(value, list) and value and len(value) <= 6
              and all(isinstance(item, (str, int, bool)) for item in value)):
            summary[key] = [
                _truncate(item, 60) if isinstance(item, str) else item
                for item in value
            ]
    return summary


def git_last_changes(root: Path,
                     rel_paths: Iterable[str]) -> Dict[str, Dict[str, str]]:
    """批量获取 schema 文件最近一次提交（单次 git log 遍历，按文件首次出现取最新）。"""
    wanted = set(rel_paths)
    result: Dict[str, Dict[str, str]] = {}
    if not wanted:
        return result
    command = [
        "git", "-C", str(root), "log",
        "--format=%x1e%h%x1f%ad%x1f%an%x1f%s", "--date=short",
        "--name-only", "--", "meta/schemas",
    ]
    try:
        proc = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001 - 非 git 环境降级为空
        return result
    pending: Dict[str, str] = {}
    try:
        for raw_line in proc.stdout:
            decoded = raw_line.decode("utf-8", "replace")
            if not decoded.strip():
                continue
            if decoded.startswith("\x1e"):
                parts = decoded[1:].strip().split("\x1f")
                if len(parts) >= 4:
                    pending = {
                        "commit": parts[0],
                        "date": parts[1],
                        "author": parts[2],
                        "subject": parts[3],
                    }
                continue
            line = decoded.strip()
            if line in wanted and line not in result and pending:
                result[line] = pending
                if len(result) == len(wanted):
                    break
    finally:
        try:
            proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()
    return result


def git_last_change(root: Path, rel_path: str) -> Dict[str, str]:
    """单个 schema 文件最近一次提交（谁改的 / 何时 / 哪个 commit）。"""
    return git_last_changes(root, [rel_path]).get(rel_path, {})


def _entries_with_blocks(docs: Iterable[Tuple[str, Any]]
                         ) -> List[Tuple[Any, Any]]:
    docs_list = list(docs)
    raw_by_label = {label: raw for label, raw in docs_list}
    result: List[Tuple[Any, Any]] = []
    for entry in collect_rule_entries(docs_list):
        if not entry.full_id:
            continue
        block = resolve_block(raw_by_label.get(entry.label), entry.path)
        result.append((entry, block))
    return result


def fingerprints_from_docs(docs: Optional[Iterable[Tuple[str, Any]]] = None,
                           root: Path = ROOT) -> Dict[str, str]:
    """当前规则声明指纹映射 {rule_id: sha256}。"""
    docs_loaded = (list(docs) if docs is not None
                   else rem.load_tracked_schema_docs(root))
    return {
        entry.full_id: fingerprint_block(block)
        for entry, block in _entries_with_blocks(docs_loaded)
    }


def build_catalog(root: Path = ROOT) -> Dict[str, Any]:
    docs = rem.load_tracked_schema_docs(root)
    matrix = rem.build_payload(docs=docs, root=root)
    entries = collect_rule_entries(docs)
    raw_by_label = {label: raw for label, raw in docs}
    matrix_by_id = {item["id"]: item for item in matrix.get("rules", [])}
    kinds = matrix.get("kinds", {})
    last_change_cache: Dict[str, Dict[str, str]] = git_last_changes(
        root, ["meta/schemas/%s" % label for label, _raw in docs])

    rules: List[Dict[str, Any]] = []
    for entry in entries:
        full_id = entry.full_id
        if not full_id:
            continue
        block = resolve_block(raw_by_label.get(entry.label), entry.path)
        detail = kinds.get(entry.kind, {})
        consumers = [
            "%s:%s" % (item["module"], item["symbol"])
            for item in detail.get("consumers", [])
        ]
        # [DTBO-09 M5] guard 条目的 handler 即运行期消费者（module:symbol）
        if entry.kind == "guard" and isinstance(block, dict):
            handler = str(block.get("handler") or "").strip()
            if handler and handler not in consumers:
                consumers.insert(0, handler)
        matrix_rule = matrix_by_id.get(full_id, {})
        item: Dict[str, Any] = {
            "id": full_id,
            "object_id": entry.object_id,
            "kind": entry.kind,
            "schema": entry.label,
            "path": entry.path,
            "enabled": bool(entry.enabled),
            "status": matrix_rule.get("status", ""),
            "domain": classify_domain(entry.object_id),
            "layer": LAYER_PLATFORM,
            "fingerprint": fingerprint_block(block),
            "summary": summarize_block(block),
            "consumers": consumers,
            "tests": list(detail.get("tests", [])),
            "last_change": last_change_cache.get(
                "meta/schemas/%s" % entry.label, {}),
        }
        if "exempt" in matrix_rule:
            item["exempt"] = matrix_rule["exempt"]
        if "bypass" in matrix_rule:
            item["bypass"] = matrix_rule["bypass"]
        rules.append(item)

    rules.sort(key=lambda item: item["id"])
    digest = hashlib.sha256(canonical_json(
        [{"id": item["id"], "fingerprint": item["fingerprint"]}
         for item in rules]).encode("utf-8")).hexdigest()

    kind_counts = Counter(item["kind"] for item in rules)
    domain_counts = Counter(item["domain"] for item in rules)
    status_counts = Counter(item["status"] for item in rules)
    layer_counts = Counter(item["layer"] for item in rules)
    return {
        "version": 1,
        "generated_by": GENERATED_BY,
        "note": "规则编目生成物（禁止手改）；规则 ID + 执行状态 + 影响面 + 最近变更来源",
        "source": {
            "schemas": "git tracked meta/schemas/*.yaml",
            "matrix": "meta/generated/rule_execution_matrix.json",
            "snapshot": "meta/schemas/.rule_ids_snapshot.json",
        },
        "summary": {
            "total": len(rules),
            "catalog_digest": digest,
            "by_kind": dict(sorted(kind_counts.items())),
            "by_domain": dict(sorted(domain_counts.items())),
            "by_status": dict(sorted(status_counts.items())),
            "by_layer": dict(sorted(layer_counts.items())),
        },
        "rules": rules,
    }


def render_catalog(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_catalog(path: Path = OUT_PATH, root: Path = ROOT) -> Dict[str, Any]:
    payload = build_catalog(root=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_catalog(payload))
    return payload


def _snapshot_ids(path: Path) -> Optional[List[str]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ids = payload.get("ids")
    return [str(item) for item in ids] if isinstance(ids, list) else None


def check_catalog(path: Path = OUT_PATH, root: Path = ROOT,
                  snapshot_path: Optional[Path] = None
                  ) -> Tuple[List[str], Dict[str, Any]]:
    """编目一致性：生成物 == tracked YAML/矩阵重放；规则 ID 集合 == 规则 ID 快照。"""
    problems: List[str] = []
    payload = build_catalog(root=root)
    expected = render_catalog(payload)
    try:
        actual = path.read_text(encoding="utf-8")
    except OSError:
        problems.append("缺少规则编目产物: %s" % path)
        return problems, payload
    if _normalize(actual) != _normalize(expected):
        problems.append(
            "规则编目产物与当前 YAML/执行矩阵重放不一致（生成物禁止手改），"
            "请执行 python -m meta.tools.rule_catalog --write")

    snap_path = snapshot_path or (
        SNAPSHOT_PATH if root == ROOT
        else root / "meta/schemas/.rule_ids_snapshot.json")
    snap_ids = _snapshot_ids(snap_path)
    if snap_ids is None:
        problems.append("读取规则 ID 快照失败: %s" % snap_path)
    else:
        catalog_ids = {item["id"] for item in payload.get("rules", [])}
        missing = sorted(set(snap_ids) - catalog_ids)
        extra = sorted(catalog_ids - set(snap_ids))
        if missing or extra:
            problems.append(
                "规则编目与规则 ID 快照不一致: 缺少=%s 多出=%s"
                % (missing[:5], extra[:5]))
    return problems, payload


def catalog_fingerprints(catalog: Dict[str, Any]) -> Dict[str, str]:
    return {
        str(item["id"]): str(item.get("fingerprint", ""))
        for item in catalog.get("rules", [])
        if item.get("id")
    }


def diff_rule_declarations(current: Dict[str, str],
                           baseline: Dict[str, str]) -> Dict[str, List[str]]:
    """规则声明变更清单：新增 / 删除 / 修改（指纹变化）。"""
    current = current or {}
    baseline = baseline or {}
    added = sorted(set(current) - set(baseline))
    removed = sorted(set(baseline) - set(current))
    changed = sorted(
        rid for rid in set(current) & set(baseline)
        if current[rid] != baseline[rid])
    return {"added": added, "removed": removed, "changed": changed}


def load_reports(path: Path = REPORTS_PATH) -> Dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def validate_reports(payload: Any, root: Path = ROOT) -> List[str]:
    """影响面报告结构校验：batch/commit/owner/spec_ref/rules/impact(services,tests,seeds)。

    spec_ref 必须指向仓库内存在的 spec 实施记录文件，且文件内容包含该报告批次号
    （保证规则变更同时落到 spec 实施记录）。
    """
    if not isinstance(payload, dict):
        return ["影响面报告配置必须是 JSON 对象"]
    reports = payload.get("reports")
    if not isinstance(reports, list):
        return ["影响面报告配置缺少 reports 列表"]
    problems: List[str] = []
    for index, report in enumerate(reports):
        tag = "reports[%d]" % index
        if not isinstance(report, dict):
            problems.append("%s 必须是对象" % tag)
            continue
        for key in ("batch", "commit", "owner", "spec_ref"):
            value = report.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append("%s 缺少字段 %s" % (tag, key))
        spec_ref = report.get("spec_ref")
        batch = report.get("batch")
        if isinstance(spec_ref, str) and spec_ref.strip():
            spec_rel = spec_ref.split("#", 1)[0].strip()
            spec_path = Path(spec_rel)
            if not spec_path.is_absolute():
                spec_path = root / spec_rel
            if not spec_path.is_file():
                problems.append("%s.spec_ref 指向的 spec 不存在: %s" % (tag, spec_ref))
            elif isinstance(batch, str) and batch.strip():
                text = spec_path.read_text(encoding="utf-8", errors="ignore")
                if batch.strip() not in text:
                    problems.append(
                        "%s.spec_ref 实施记录未包含批次 %s: %s" % (tag, batch, spec_ref))
        rule_ids = report.get("rules")
        if (not isinstance(rule_ids, list) or not rule_ids
                or not all(isinstance(item, str) and item.strip()
                           for item in rule_ids)):
            problems.append("%s.rules 必须是非空规则 ID 列表" % tag)
        impact = report.get("impact")
        if not isinstance(impact, dict):
            problems.append("%s 缺少 impact（services/tests/seeds 影响面）" % tag)
            continue
        for key in ("services", "tests", "seeds"):
            if not isinstance(impact.get(key), list):
                problems.append("%s.impact.%s 必须是列表" % (tag, key))
    return problems


def check_change_reports(current: Dict[str, str],
                         baseline: Dict[str, str],
                         reports: Any,
                         env_exempt: str = "",
                         root: Path = ROOT) -> List[str]:
    """规则声明变更必须登记影响面报告；环境变量非空时显式豁免。"""
    diff = diff_rule_declarations(current, baseline)
    changed_ids = diff["added"] + diff["changed"] + diff["removed"]
    if not changed_ids:
        return []
    if isinstance(env_exempt, str) and env_exempt.strip():
        return []
    report_problems = validate_reports(reports, root=root)
    if report_problems:
        return report_problems
    covered = set()
    for report in reports.get("reports", []):
        covered.update(str(item) for item in report.get("rules", []))
    kind_of: Dict[str, str] = {}
    for rid in diff["added"]:
        kind_of[rid] = "added"
    for rid in diff["changed"]:
        kind_of[rid] = "changed"
    for rid in diff["removed"]:
        kind_of[rid] = "removed"
    problems: List[str] = []
    for rid in changed_ids:
        if rid not in covered:
            problems.append(
                "规则声明变更未登记影响面报告: %s (%s)" % (rid, kind_of[rid]))
    if problems:
        problems.append(
            "请执行 python -m meta.tools.rule_impact --rule <规则ID> 生成影响面，"
            "并在 meta/config/rule_change_reports.json 登记 "
            "batch/commit/owner/spec_ref/rules/impact")
    return problems


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="规则编目生成与一致性校验")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="生成规则编目 JSON")
    group.add_argument("--check", action="store_true",
                       help="校验编目一致性与规则 ID 快照一致")
    args = parser.parse_args(argv)

    if args.write:
        payload = write_catalog()
        summary = payload["summary"]
        print("wrote %s total=%d digest=%s" % (
            OUT_PATH, summary["total"], summary["catalog_digest"][:12]))
        return 0

    problems, payload = check_catalog()
    summary = payload["summary"]
    print("total=%d digest=%s by_status=%s" % (
        summary["total"], summary["catalog_digest"][:12], summary["by_status"]))
    for problem in problems:
        print("PROBLEM: %s" % problem)
    if problems:
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
