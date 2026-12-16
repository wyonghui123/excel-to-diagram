"""[B19 2026-12-16] 规则影响面报告 CLI。

给定规则 ID / 对象 ID / schema 文件，输出受影响的服务、测试、种子、迁移与 API/UI 引用：
  · 服务：kind 统一执行消费点（`rule_execution_matrix.KIND_CONSUMERS`）+ tracked
    `meta/services`、`meta/core` 中引用对象 ID / 表名 / 规则 ID 的文件；
  · API：`meta/api` 中引用同一批标识符的文件；
  · UI：前端 `src/`（.js/.ts/.vue/.tsx/.jsx）中引用同一批标识符的文件；
  · 测试：kind 验收测试 + `meta/tests` 中引用同一批标识符的文件；
  · 种子 / 迁移：`meta/seeds`、`meta/migrations` 中引用对象 ID / 表名的文件。

用法：
    python -m meta.tools.rule_impact --rule sales_order:deletion:so_restrict
    python -m meta.tools.rule_impact --object sales_order --json
    python -m meta.tools.rule_impact --schema sales_order.yaml
    python -m meta.tools.rule_impact --file meta/schemas/sales_order.yaml
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from meta.core.rule_ids import RuleIdEntry, collect_rule_entries
from meta.tools import rule_execution_matrix as rem
from meta.tools.rule_catalog import (
    fingerprint_block,
    resolve_block,
    summarize_block,
)

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = (
    "meta/services",
    "meta/api",
    "meta/core",
    "meta/tests",
    "meta/seeds",
    "meta/migrations",
    "src",
)
SERVICE_PREFIXES = ("meta/services/", "meta/core/")
API_PREFIXES = ("meta/api/",)
UI_PREFIXES = ("src/",)
UI_SUFFIXES = (".js", ".ts", ".vue", ".tsx", ".jsx")
MAX_FILE_BYTES = 2 * 1024 * 1024


def _schema_tables(docs: Iterable[Tuple[str, Any]]) -> Dict[str, List[str]]:
    tables: Dict[str, List[str]] = {}
    for _label, raw in docs:
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        object_id = str(raw.get("id") or "").strip()
        if not object_id:
            continue
        names: Set[str] = set()
        for key in ("table_name", "table", "physical_table"):
            value = raw.get(key)
            if value:
                names.add(str(value).strip())
        if names:
            tables.setdefault(object_id, [])
            for name in sorted(names):
                if name not in tables[object_id]:
                    tables[object_id].append(name)
    return tables


def select_targets(entries: Sequence[RuleIdEntry],
                   docs: Sequence[Tuple[str, Any]], *,
                   rule_id: str = "", object_id: str = "",
                   schema: str = "") -> List[Tuple[RuleIdEntry, Any]]:
    """按 --rule / --object / --schema 过滤目标规则，返回 [(entry, block)]。"""
    raw_by_label = {label: raw for label, raw in docs}
    schema_name = Path(schema).name if schema else ""
    selected: List[Tuple[RuleIdEntry, Any]] = []
    for entry in entries:
        if not entry.full_id:
            continue
        if rule_id and entry.full_id != rule_id:
            continue
        if object_id and entry.object_id != object_id:
            continue
        if schema_name and entry.label != schema_name:
            continue
        if not (rule_id or object_id or schema_name):
            continue
        block = resolve_block(raw_by_label.get(entry.label), entry.path)
        selected.append((entry, block))
    return selected


def _collect_tokens(selected: Sequence[Tuple[RuleIdEntry, Any]],
                    tables: Dict[str, List[str]]) -> List[str]:
    tokens: Set[str] = set()
    for entry, _block in selected:
        tokens.add(entry.object_id)
        tokens.add(entry.full_id)
        for table in tables.get(entry.object_id, []):
            tokens.add(table)
    return sorted(token for token in tokens if token)


def _kind_surface(kinds: Set[str]) -> Tuple[Set[str], Set[str]]:
    services: Set[str] = set()
    tests: Set[str] = set()
    for kind in kinds:
        config = rem.KIND_CONSUMERS.get(kind, {})
        for consumer in config.get("consumers", []):
            services.add(consumer["module"])
        for test in config.get("tests", []):
            tests.add(test)
    return services, tests


def impact_payload(docs: Sequence[Tuple[str, Any]],
                   files: Dict[str, str], *,
                   rule_id: str = "", object_id: str = "",
                   schema: str = "") -> Dict[str, Any]:
    """纯函数：由 schema 文档与文件索引（{相对路径: 文本}）计算影响面。"""
    docs_list = list(docs)
    entries = collect_rule_entries(docs_list)
    selected = select_targets(entries, docs_list, rule_id=rule_id,
                              object_id=object_id, schema=schema)
    tables = _schema_tables(docs_list)
    tokens = _collect_tokens(selected, tables)
    rule_records: List[Dict[str, Any]] = []
    kinds: Set[str] = set()
    for entry, block in selected:
        kinds.add(entry.kind)
        rule_records.append({
            "id": entry.full_id,
            "object_id": entry.object_id,
            "kind": entry.kind,
            "schema": entry.label,
            "path": entry.path,
            "fingerprint": fingerprint_block(block),
            "summary": summarize_block(block),
        })
    rule_records.sort(key=lambda item: item["id"])
    services, tests = _kind_surface(kinds)
    api: Set[str] = set()
    ui: Set[str] = set()
    seeds: Set[str] = set()
    migrations: Set[str] = set()
    if tokens:
        for rel in sorted(files):
            text = files[rel]
            if not any(token in text for token in tokens):
                continue
            if rel.startswith(SERVICE_PREFIXES):
                services.add(rel)
            elif rel.startswith(API_PREFIXES):
                api.add(rel)
            elif rel.startswith(UI_PREFIXES):
                if rel.endswith(UI_SUFFIXES):
                    ui.add(rel)
            elif rel.startswith("meta/tests/"):
                tests.add(rel)
            elif rel.startswith("meta/seeds/"):
                seeds.add(rel)
            elif rel.startswith("meta/migrations/"):
                migrations.add(rel)
    affected = {
        "services": sorted(services),
        "api": sorted(api),
        "ui": sorted(ui),
        "tests": sorted(tests),
        "seeds": sorted(seeds),
        "migrations": sorted(migrations),
    }
    return {
        "version": 1,
        "generated_by": "meta/tools/rule_impact.py",
        "target": {
            "rule": rule_id or "",
            "object": object_id or "",
            "schema": schema or "",
        },
        "counts": {
            "rules": len(rule_records),
            "services": len(affected["services"]),
            "api": len(affected["api"]),
            "ui": len(affected["ui"]),
            "tests": len(affected["tests"]),
            "seeds": len(affected["seeds"]),
            "migrations": len(affected["migrations"]),
        },
        "affected": affected,
        "rules": rule_records,
    }


def _git_ls_files(root: Path, directory: str) -> List[str]:
    try:
        output = subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "-z", "--", directory],
            stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        return []
    return [item for item in output.decode("utf-8", "replace").split("\0") if item]


def collect_files(root: Path = ROOT,
                  dirs: Sequence[str] = SCAN_DIRS) -> Dict[str, str]:
    files: Dict[str, str] = {}
    for directory in dirs:
        for rel in _git_ls_files(root, directory):
            if rel.startswith(UI_PREFIXES) and not rel.endswith(UI_SUFFIXES):
                continue
            path = root / rel
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                files[rel] = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
    return files


def build_impact(root: Path = ROOT, *, rule_id: str = "",
                 object_id: str = "", schema: str = "") -> Dict[str, Any]:
    docs = rem.load_tracked_schema_docs(root)
    entries = collect_rule_entries(docs)
    selected = select_targets(entries, docs, rule_id=rule_id,
                              object_id=object_id, schema=schema)
    if not selected:
        payload = impact_payload(docs, {}, rule_id=rule_id,
                                 object_id=object_id, schema=schema)
        return payload
    files = collect_files(root)
    return impact_payload(docs, files, rule_id=rule_id,
                          object_id=object_id, schema=schema)


def _print_human(payload: Dict[str, Any]) -> None:
    counts = payload["counts"]
    print("规则: %d | 服务: %d | API: %d | UI: %d | 测试: %d | 种子: %d | 迁移: %d" % (
        counts["rules"], counts["services"], counts["api"], counts["ui"],
        counts["tests"], counts["seeds"], counts["migrations"]))
    for rid in [item["id"] for item in payload["rules"]]:
        print("RULE %s" % rid)
    for section in ("services", "api", "ui", "tests", "seeds", "migrations"):
        print("[%s] %d" % (section, len(payload["affected"][section])))
        for item in payload["affected"][section]:
            print("  %s" % item)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="规则影响面报告")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--rule", help="完整规则 ID（<object>:<kind>:<slug>）")
    group.add_argument("--object", help="对象 ID（schema id）")
    group.add_argument("--schema", help="schema 文件名（如 sales_order.yaml）")
    group.add_argument("--file", help="schema YAML 路径（如 meta/schemas/sales_order.yaml）")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    args = parser.parse_args(argv)

    schema_arg = args.schema or args.file or ""
    payload = build_impact(rule_id=args.rule or "",
                           object_id=args.object or "",
                           schema=schema_arg)
    if not payload["rules"]:
        target = args.rule or args.object or args.schema or args.file
        print("未匹配到规则: %s" % target, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_human(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
