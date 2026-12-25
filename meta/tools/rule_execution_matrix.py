# -*- coding: utf-8 -*-
"""[B18 2026-12-16] 规则执行闭环矩阵：四态判定 + 绕过扫描 + 豁免棘轮。

口径（spec §6 B18）：
  · 输入只取 **git tracked** 的 `meta/schemas/*.yaml` 与 `meta/services|api/*.py`，
    保证任意 clean checkout 重放结果一致；
  · 四态：enforced（有消费点 + 有测试）/ declared_only / untested / bypassable；
  · 绕过扫描（AST 字符串常量）：
      - 裸 `UPDATE <table> SET ... status = ...` → state_transition / state_field_policy；
      - 服务直删 `DELETE FROM <table>` → deletion；
      - 直写 `number_sequences`（统一执行点除外）→ numbering；
  · 豁免白名单（`meta/config/rule_execution_exemptions.json`）只允许 declared_only /
    untested 且非主域，必须带 owner + expires_at + reason，数量棘轮只减不增；
  · 主域（sales_order / purchase_order / fulfillment_order / work_order /
    inventory_reservation）declared_only 与 bypassable 清零。

用法：
    python -m meta.tools.rule_execution_matrix --write
    python -m meta.tools.rule_execution_matrix --check
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core import yaml_compat as yaml

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "meta" / "schemas"
CONFIG_PATH = ROOT / "meta" / "config" / "rule_execution_exemptions.json"
OUT_PATH = ROOT / "meta" / "generated" / "rule_execution_matrix.json"
SCAN_DIRS = ("meta/services", "meta/api")

#: 主域对象：declared_only / bypassable 必须清零
MAIN_DOMAIN_OBJECTS = (
    "sales_order",
    "purchase_order",
    "fulfillment_order",
    "work_order",
    "inventory_reservation",
)

STATUS_ENFORCED = "enforced"
STATUS_DECLARED_ONLY = "declared_only"
STATUS_UNTESTED = "untested"
STATUS_BYPASSABLE = "bypassable"

STATUS_LABELS = (STATUS_ENFORCED, STATUS_DECLARED_ONLY,
                 STATUS_UNTESTED, STATUS_BYPASSABLE)

#: 各 kind 的运行期消费者与验收测试（符号存在性 + 测试文件存在性共同决定状态）
KIND_CONSUMERS: Dict[str, Dict[str, Any]] = {
    "state_transition": {
        "consumers": [
            {"module": "meta/core/state_action.py", "symbol": "apply_state"},
            {"module": "meta/core/transition_service.py",
             "symbol": "TransitionService"},
            {"module": "meta/core/rule_executor.py",
             "symbol": "StateTransitionExecutor"},
        ],
        "tests": [
            "meta/tests/service/state/test_state_transition_all.py",
            "meta/tests/service/transition/test_transition_all.py",
        ],
    },
    "validation": {
        "consumers": [
            {"module": "meta/core/record_validations.py",
             "symbol": "validate_record"},
            {"module": "meta/core/rule_executor.py", "symbol": "ValidationExecutor"},
        ],
        "tests": [
            "meta/tests/service/record/test_validation_rule_execution.py",
        ],
    },
    "validations": {
        "consumers": [
            {"module": "meta/core/record_validations.py",
             "symbol": "validate_record"},
        ],
        "tests": [
            "meta/tests/service/record/test_record_validations.py",
        ],
    },
    "constraint": {
        "consumers": [
            {"module": "meta/core/rule_executor.py", "symbol": "RuleExecutor"},
        ],
        "tests": [
            "meta/tests/_yaml_driver/test_yaml_driven_constraints.py",
        ],
    },
    "default": {
        "consumers": [
            {"module": "meta/core/rule_executor.py", "symbol": "DefaultExecutor"},
        ],
        "tests": [
            "meta/tests/service/default/test_default_rule_integration.py",
            "meta/tests/service/items/test_items_default_rules.py",
        ],
    },
    "deletion": {
        "consumers": [
            {"module": "meta/services/deletion_service.py",
             "symbol": "DeletionService"},
            {"module": "meta/core/reference_restrict_checker.py",
             "symbol": "ReferenceRestrictChecker"},
        ],
        "tests": [
            "meta/tests/service/deletion/test_deletion_service.py",
        ],
    },
    "approval": {
        "consumers": [
            {"module": "meta/core/approval_meta_loader.py",
             "symbol": "get_approval_meta"},
        ],
        "tests": [
            "meta/tests/service/approval/test_approval_flow_all.py",
        ],
    },
    "numbering": {
        "consumers": [
            {"module": "meta/services/document_number_service.py",
             "symbol": "resolve_document_numbering"},
        ],
        "tests": [
            "meta/tests/architecture/test_numbering_boundary.py",
            "meta/tests/architecture/test_numbering_declarations.py",
        ],
    },
    "state_field_policy": {
        "consumers": [
            {"module": "meta/services/field_policy_engine.py",
             "symbol": "FieldPolicyEngine"},
        ],
        "tests": [
            "meta/tests/service/state/test_state_field_policy_all.py",
            "meta/tests/service/field/test_field_policy.py",
        ],
    },
    "action": {
        "consumers": [
            {"module": "meta/core/action_kernel.py", "symbol": "run"},
            {"module": "meta/core/action_executor.py", "symbol": "ActionExecutor"},
            {"module": "meta/core/action_runtime_loader.py",
             "symbol": "load_declarations"},
        ],
        "tests": [
            "meta/tests/service/action/test_action_kernel.py",
            "meta/tests/unit/test_action_executor.py",
        ],
    },
    "doc_effect": {
        "consumers": [
            {"module": "meta/core/posting_primitives.py", "symbol": "build_entries"},
            {"module": "meta/core/doc_effect_validator.py",
             "symbol": "validate_object"},
            {"module": "meta/core/document_lifecycle.py",
             "symbol": "DocumentLifecycleService"},
        ],
        "tests": [
            "meta/tests/service/posting/test_posting_primitives.py",
            "meta/tests/declaration/test_doc_effect_declarations.py",
        ],
    },
    # [DTBO-09 M5 2026-12-25] validation_guards 登记（执行仍由既有 guard 代码完成）
    "guard": {
        "consumers": [
            {"module": "meta/core/yaml_loader.py",
             "symbol": "parse_validation_guards"},
            {"module": "meta/tools/domain_tx_bo_gate.py",
             "symbol": "_check_dtbo09"},
        ],
        "tests": [
            "meta/tests/declaration/test_validation_guards_registry.py",
            "meta/tests/architecture/test_domain_rule_id_guards.py",
        ],
    },
}

#: numbering 统一执行点：直写 number_sequences 的白名单模块
SEQUENCE_EXECUTION_FILES = frozenset({
    "meta/services/document_number_service.py",
    "meta/core/number_sequence_engine.py",
    # [MD-META P1 2026-12-23] 包投递适配器安装/同步 numbering 规则配置行：
    # 先经 NumberSequenceEngine.validate_pattern 校验 pattern，再落配置行；
    # 不属于运行期取号链路（取号仍统一走 document_number_service）。
    "meta/services/rule_package_delivery_service.py",
})

RE_STATUS_UPDATE = re.compile(
    r"\bUPDATE\s+[`\"]{0,1}([A-Za-z_]\w*)[`\"]{0,1}\s+SET\b((?!\bWHERE\b)[^;])*?"
    r"\bstatus\b\s*=",
    re.IGNORECASE)
RE_DELETE_FROM = re.compile(
    r"\bDELETE\s+FROM\s+[`\"]?([A-Za-z_]\w*)[`\"]?\b", re.IGNORECASE)
RE_SEQUENCE_WRITE = re.compile(
    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+[`\"]{0,1}number_sequences\b",
    re.IGNORECASE)

BYPASS_STATUS_WRITE = "status_update"
BYPASS_DIRECT_DELETE = "delete_from"
BYPASS_SEQUENCE_WRITE = "number_sequence_write"

_AFFECTED_KINDS = {
    BYPASS_STATUS_WRITE: ("state_transition", "state_field_policy"),
    BYPASS_DIRECT_DELETE: ("deletion",),
    BYPASS_SEQUENCE_WRITE: ("numbering",),
}


def _git_ls_files(pathspec: str, root: Path = ROOT) -> List[str]:
    """返回 git tracked 的路径列表（已排序）；git 不可用时回退磁盘扫描。"""
    try:
        out = subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "-z", pathspec],
            stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001 - 非 git 环境回退磁盘
        base = root / pathspec
        if base.is_dir():
            return sorted(
                p.relative_to(root).as_posix()
                for p in base.rglob("*") if p.is_file())
        return []
    return sorted(p for p in out.decode("utf-8").split("\0") if p)


def tracked_schema_files(root: Path = ROOT) -> List[Path]:
    return [
        root / rel for rel in _git_ls_files("meta/schemas", root)
        if rel.endswith(".yaml") and not Path(rel).name.startswith("_")
    ]


def load_tracked_schema_docs(root: Path = ROOT
                             ) -> List[Tuple[str, Dict[str, Any]]]:
    docs: List[Tuple[str, Dict[str, Any]]] = []
    for path in tracked_schema_files(root):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            raw = {"_error": "yaml 解析失败：%s" % exc}
        docs.append((path.name, raw))
    return docs


def build_table_map(docs: Iterable[Tuple[str, Any]]) -> Dict[str, List[str]]:
    """表名 → 对象 id 列表（来自 tracked schema 的 table_name/table 字段）。"""
    mapping: Dict[str, List[str]] = defaultdict(list)
    for _label, raw in docs:
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        object_id = str(raw.get("id") or "").strip()
        if not object_id:
            continue
        for key in ("table_name", "table", "physical_table"):
            table = raw.get(key)
            if table:
                table = str(table).strip()
                if object_id not in mapping[table]:
                    mapping[table].append(object_id)
    return {table: sorted(objs) for table, objs in mapping.items()}


def _snippet(text: str, width: int = 120) -> str:
    flat = " ".join(text.split())
    return flat[:width]


def scan_sources(sources: Dict[str, str],
                 table_map: Dict[str, List[str]]) -> List[Dict[str, Any]]:
    """扫描 {相对路径: 源码} 中的绕过写点（AST 字符串常量，可独立单测）。"""
    evidence: List[Dict[str, Any]] = []
    for rel in sorted(sources):
        source = sources[rel]
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            text = node.value
            line = getattr(node, "lineno", 0)
            for match in RE_STATUS_UPDATE.finditer(text):
                table = match.group(1)
                _append_bypass(evidence, BYPASS_STATUS_WRITE, table, rel,
                               line, text, table_map)
            for match in RE_DELETE_FROM.finditer(text):
                table = match.group(1)
                _append_bypass(evidence, BYPASS_DIRECT_DELETE, table, rel,
                               line, text, table_map)
            if rel in SEQUENCE_EXECUTION_FILES:
                continue
            if RE_SEQUENCE_WRITE.search(text):
                _append_bypass(evidence, BYPASS_SEQUENCE_WRITE,
                               "number_sequences", rel, line, text, table_map)
    evidence.sort(key=lambda item: (
        item["type"], item["file"], item["line"], item["table"]))
    return evidence


def scan_bypasses(root: Path = ROOT, *,
                  scan_dirs: Sequence[str] = SCAN_DIRS,
                  table_map: Optional[Dict[str, List[str]]] = None
                  ) -> List[Dict[str, Any]]:
    """扫描 tracked 业务代码中的绕过写点（AST 字符串常量）。"""
    if table_map is None:
        table_map = build_table_map(load_tracked_schema_docs(root))
    sources: Dict[str, str] = {}
    for dir_name in scan_dirs:
        for rel in _git_ls_files(dir_name, root):
            if not rel.endswith(".py"):
                continue
            try:
                sources[rel] = (root / rel).read_text(encoding="utf-8")
            except OSError:
                continue
    return scan_sources(sources, table_map)


def _append_bypass(evidence: List[Dict[str, Any]], kind: str, table: str,
                   rel: str, line: int, text: str,
                   table_map: Dict[str, List[str]]) -> None:
    object_ids = list(table_map.get(table, []))
    evidence.append({
        "type": kind,
        "table": table,
        "object_ids": object_ids,
        "affected_kinds": list(_AFFECTED_KINDS[kind]),
        "file": rel,
        "line": line,
        "snippet": _snippet(text),
    })


def bypass_ref(entry: Dict[str, Any]) -> str:
    return "%s@%s:%s" % (entry["type"], entry["file"], entry["line"])


def _bypass_matches_rule(entry: Dict[str, Any], object_id: str,
                         kind: str) -> bool:
    if kind not in entry["affected_kinds"]:
        return False
    if entry["type"] == BYPASS_SEQUENCE_WRITE:
        return True
    return object_id in entry["object_ids"]


def _module_has_symbol(module_rel: str, symbol: str, root: Path = ROOT) -> bool:
    path = root / module_rel
    if not path.is_file():
        return False
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(r"\b%s\b" % re.escape(symbol), source) is not None


def _detail_kind(kind: str, root: Path = ROOT) -> Dict[str, Any]:
    config = KIND_CONSUMERS.get(kind)
    if not config:
        return {
            "consumers": [],
            "tests": [],
            "consumer_ok": False,
            "test_ok": False,
        }
    consumers = [dict(item) for item in config.get("consumers", [])]
    tests = list(config.get("tests", []))
    consumer_ok = bool(consumers) and all(
        _module_has_symbol(item["module"], item["symbol"], root)
        for item in consumers)
    test_ok = bool(tests) and all((root / test).is_file() for test in tests)
    return {
        "consumers": consumers,
        "tests": tests,
        "consumer_ok": consumer_ok,
        "test_ok": test_ok,
    }


def compute_rule_status(*, enabled: bool, consumer_ok: bool, test_ok: bool,
                        has_bypass: bool) -> str:
    """四态判定：disabled/无消费点 → declared_only；绕过 → bypassable；无测试 → untested；否则 enforced。"""
    if not enabled or not consumer_ok:
        return STATUS_DECLARED_ONLY
    if has_bypass:
        return STATUS_BYPASSABLE
    if not test_ok:
        return STATUS_UNTESTED
    return STATUS_ENFORCED


def load_exemptions(path: Path = CONFIG_PATH) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def build_payload(*, docs: Optional[Iterable[Tuple[str, Any]]] = None,
                  bypasses: Optional[List[Dict[str, Any]]] = None,
                  exemptions: Optional[Dict[str, Any]] = None,
                  root: Path = ROOT,
                  kind_details: Optional[Dict[str, Dict[str, Any]]] = None
                  ) -> Dict[str, Any]:
    from meta.core.rule_ids import RULE_KINDS, collect_rule_entries

    if docs is None:
        docs_loaded = load_tracked_schema_docs(root)
    else:
        docs_loaded = list(docs)
    if bypasses is None:
        table_map = build_table_map(docs_loaded)
        bypasses = scan_bypasses(root, table_map=table_map)
    if exemptions is None:
        exemptions = load_exemptions(CONFIG_PATH if root == ROOT else
                                     root / "meta/config/rule_execution_exemptions.json")
    exempt_rules = exemptions.get("exemptions") if isinstance(exemptions, dict) else {}
    if not isinstance(exempt_rules, dict):
        exempt_rules = {}

    kinds = {kind: _detail_kind(kind, root) for kind in sorted(RULE_KINDS)}
    if kind_details:
        kinds.update(kind_details)

    entries = collect_rule_entries(docs_loaded)
    rules: List[Dict[str, Any]] = []
    for entry in entries:
        full_id = entry.full_id
        detail = kinds.get(entry.kind, {})
        matching = [
            item for item in bypasses
            if _bypass_matches_rule(item, entry.object_id, entry.kind)
        ]
        status = compute_rule_status(
            enabled=entry.enabled,
            consumer_ok=bool(detail.get("consumer_ok")),
            test_ok=bool(detail.get("test_ok")),
            has_bypass=bool(matching),
        )
        rule: Dict[str, Any] = {
            "id": full_id,
            "object_id": entry.object_id,
            "kind": entry.kind,
            "schema": entry.label,
            "path": entry.path,
            "enabled": bool(entry.enabled),
            "status": status,
        }
        if matching:
            rule["bypass"] = [bypass_ref(item) for item in matching]
        exempt = exempt_rules.get(full_id)
        if isinstance(exempt, dict):
            rule["exempt"] = {
                "owner": exempt.get("owner", ""),
                "expires_at": exempt.get("expires_at", ""),
                "reason": exempt.get("reason", ""),
            }
        rules.append(rule)
    rules.sort(key=lambda item: (item["object_id"], item["kind"],
                                 item["path"], item["id"]))

    status_counts = Counter(item["status"] for item in rules)
    by_kind: Dict[str, Dict[str, Any]] = {}
    kind_status: Dict[str, Counter] = defaultdict(Counter)
    for item in rules:
        kind_status[item["kind"]][item["status"]] += 1
    for kind in sorted(kind_status):
        counts = kind_status[kind]
        by_kind[kind] = {
            "total": sum(counts.values()),
            "status": {label: counts.get(label, 0) for label in STATUS_LABELS},
        }

    main_rules = [item for item in rules
                  if item["object_id"] in MAIN_DOMAIN_OBJECTS]
    payload = {
        "version": 1,
        "generated_by": "meta/tools/rule_execution_matrix.py",
        "note": "tracked-only 口径；四态 enforced/declared_only/untested/bypassable",
        "scope": {
            "schemas": "git tracked meta/schemas/*.yaml",
            "code": list(SCAN_DIRS),
        },
        "summary": {
            "total": len(rules),
            "status": {label: status_counts.get(label, 0)
                       for label in STATUS_LABELS},
            "exempt": len([item for item in rules if "exempt" in item]),
            "main_domains": list(MAIN_DOMAIN_OBJECTS),
            "main_domain_declared_only": len([
                item for item in main_rules
                if item["status"] == STATUS_DECLARED_ONLY]),
            "main_domain_bypassable": len([
                item for item in main_rules
                if item["status"] == STATUS_BYPASSABLE]),
        },
        "kinds": kinds,
        "by_kind": by_kind,
        "bypasses": bypasses,
        "rules": rules,
    }
    return payload


def parse_iso_date(value: Any) -> Optional[date]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def validate_exemptions(payload: Dict[str, Any], exemptions: Dict[str, Any],
                        today: Optional[date] = None) -> List[str]:
    """校验豁免白名单：主域清零、字段完整、未过期、仅 declared_only/untested、棘轮只减不增。"""
    today = today or date.today()
    problems: List[str] = []
    rules = {item["id"]: item for item in payload.get("rules", [])}
    if not isinstance(exemptions, dict):
        return ["豁免配置必须是 JSON 对象"]

    ratchet = exemptions.get("ratchet")
    initial_total = None
    if not isinstance(ratchet, dict) or not isinstance(ratchet.get("initial_total"), int):
        problems.append("豁免配置缺少整数棘轮基线 ratchet.initial_total")
    else:
        initial_total = ratchet["initial_total"]

    exempt_map = exemptions.get("exemptions")
    if not isinstance(exempt_map, dict):
        problems.append("豁免配置缺少 exemptions 映射")
        exempt_map = {}

    exempt_count = len(exempt_map)
    if initial_total is not None:
        if exempt_count > initial_total:
            problems.append(
                "豁免数量 %d 超过棘轮基线 %d（只减不增）" % (exempt_count, initial_total))
        elif exempt_count < initial_total:
            problems.append(
                "豁免数量 %d 已低于棘轮基线 %d，需同步收紧 initial_total"
                % (exempt_count, initial_total))

    for rid in sorted(exempt_map):
        item = exempt_map[rid]
        rule = rules.get(rid)
        if not isinstance(item, dict):
            problems.append("豁免条目必须是对象: %s" % rid)
            continue
        for field_name in ("owner", "expires_at", "reason"):
            value = item.get(field_name)
            if not isinstance(value, str) or not value.strip():
                problems.append("豁免缺少 %s: %s" % (field_name, rid))
        expires_at = parse_iso_date(item.get("expires_at"))
        if expires_at is not None and expires_at < today:
            problems.append("豁免已过期（%s < %s）: %s"
                            % (expires_at.isoformat(), today.isoformat(), rid))
        if rule is None:
            problems.append("豁免指向不存在的规则: %s" % rid)
            continue
        if rule["object_id"] in MAIN_DOMAIN_OBJECTS:
            problems.append("主域规则不得豁免: %s" % rid)
        if rule["status"] not in (STATUS_DECLARED_ONLY, STATUS_UNTESTED):
            problems.append(
                "豁免仅适用于 declared_only/untested（当前 %s）: %s"
                % (rule["status"], rid))

    for item in payload.get("rules", []):
        if item["object_id"] not in MAIN_DOMAIN_OBJECTS:
            continue
        if item["status"] == STATUS_DECLARED_ONLY:
            problems.append("主域存在 declared_only 规则: %s" % item["id"])
        if item["status"] == STATUS_BYPASSABLE:
            problems.append("主域存在 bypassable 规则: %s" % item["id"])
    return problems


def render_payload(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def write_matrix(path: Path = OUT_PATH, root: Path = ROOT) -> Dict[str, Any]:
    payload = build_payload(root=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(render_payload(payload))
    return payload


def check_matrix(path: Path = OUT_PATH, root: Path = ROOT
                 ) -> Tuple[List[str], Dict[str, Any]]:
    payload = build_payload(root=root)
    exemptions = load_exemptions(
        CONFIG_PATH if root == ROOT else root / "meta/config/rule_execution_exemptions.json")
    problems = validate_exemptions(payload, exemptions)
    expected = render_payload(payload)
    try:
        actual = path.read_text(encoding="utf-8")
    except OSError:
        problems.append("缺少矩阵产物: %s" % path)
        return problems, payload
    if _normalize(actual) != _normalize(expected):
        problems.append("矩阵产物与 tracked schema 重放结果不一致，请重新 --write")
    return problems, payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="规则执行闭环矩阵")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="生成矩阵 JSON")
    group.add_argument("--check", action="store_true", help="校验产物一致与豁免合法")
    args = parser.parse_args(argv)

    if args.write:
        payload = write_matrix()
        summary = payload["summary"]
        print("wrote %s total=%d status=%s exempt=%d" % (
            OUT_PATH, summary["total"], summary["status"], summary["exempt"]))
        problems = validate_exemptions(payload, load_exemptions())
        for problem in problems:
            print("PROBLEM: %s" % problem)
        return 1 if problems else 0

    problems, payload = check_matrix()
    summary = payload["summary"]
    print("total=%d status=%s exempt=%d" % (
        summary["total"], summary["status"], summary["exempt"]))
    for problem in problems:
        print("PROBLEM: %s" % problem)
    if problems:
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
