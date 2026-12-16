"""[B19 2026-12-16] 规则变更统一预检入口。

一次跑通：
  1. `lint_metamodel --all`（含规则 ID 格式/唯一性/别名门禁）
  2. `declaration_gate`（YAML 声明错误 / 未登记消费者键）
  3. `platform_check --schema --actions --policy --transitions --taxonomy`
  4. `migration_equivalence --check`（B15 fresh vs upgrade 等价）
  5. `rule_catalog --check`（编目与 YAML + 规则 ID 快照一致，生成物禁止手改）
  6. `rule_execution_matrix --check`（规则执行闭环矩阵与产物一致）
  7. 规则声明变更影响面报告审计（未登记变更 / spec_ref 缺失直接失败）

用法：
    python -m meta.tools.rule_preflight
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.tools import rule_catalog as catalog
from meta.tools import rule_execution_matrix as rem

ROOT = Path(__file__).resolve().parents[2]


def _run_step(name: str, command: List[str], timeout: int = 900
              ) -> Dict[str, Any]:
    started = time.time()
    try:
        proc = subprocess.run(
            command, cwd=str(ROOT), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=timeout)
        output = proc.stdout.decode("utf-8", "replace")
        code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.output or b"").decode("utf-8", "replace")
        code = 124
        output += "\nTIMEOUT after %ss" % timeout
    return {
        "name": name,
        "exit": code,
        "elapsed": round(time.time() - started, 2),
        "output": output,
    }


def _audit_rule_changes(root: Path = ROOT) -> Dict[str, Any]:
    started = time.time()
    problems: List[str] = []
    lines: List[str] = []
    try:
        catalog_payload = json.loads(
            catalog.OUT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append("读取规则编目产物失败: %s" % exc)
        catalog_payload = None
    if isinstance(catalog_payload, dict):
        docs = rem.load_tracked_schema_docs(root)
        current = catalog.fingerprints_from_docs(docs)
        baseline = catalog.catalog_fingerprints(catalog_payload)
        reports = catalog.load_reports()
        problems.extend(catalog.check_change_reports(
            current, baseline, reports,
            env_exempt=os.environ.get(catalog.ENV_EXEMPT, ""), root=root))
        diff = catalog.diff_rule_declarations(current, baseline)
        lines.append("声明变更: added=%d changed=%d removed=%d" % (
            len(diff["added"]), len(diff["changed"]),
            len(diff["removed"])))
    return {
        "name": "rule_change_reports",
        "exit": 1 if problems else 0,
        "elapsed": round(time.time() - started, 2),
        "output": "\n".join(lines + problems),
    }


def _tail(text: str, limit: int = 8) -> str:
    rows = [row for row in text.strip().splitlines() if row.strip()]
    return "\n".join(rows[-limit:])


def _steps() -> List[Tuple[str, List[str]]]:
    python = sys.executable
    return [
        ("lint_metamodel", [python, "-m", "meta.tools.lint_metamodel", "--all"]),
        ("declaration_gate", [python, "-m", "meta.tools.declaration_gate"]),
        ("platform_check",
         [python, "-m", "meta.tools.platform_check", "--schema", "--actions",
          "--policy", "--transitions", "--taxonomy"]),
        ("migration_equivalence",
         [python, "-m", "meta.tools.migration_equivalence", "--check"]),
        ("rule_catalog", [python, "-m", "meta.tools.rule_catalog", "--check"]),
        ("rule_execution_matrix",
         [python, "-m", "meta.tools.rule_execution_matrix", "--check"]),
    ]


def run_preflight(root: Path = ROOT) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for name, command in _steps():
        result = _run_step(name, command)
        results.append(result)
        status = "PASS" if result["exit"] == 0 else "FAIL"
        print("[%s] %s (%.2fs)" % (status, name, result["elapsed"]))
        if result["exit"] == 0:
            print(_tail(result["output"], 3))
        else:
            print(result["output"].strip()[-4000:])
    audit = _audit_rule_changes(root)
    results.append(audit)
    status = "PASS" if audit["exit"] == 0 else "FAIL"
    print("[%s] %s (%.2fs)" % (status, audit["name"], audit["elapsed"]))
    print(_tail(audit["output"], 6))
    return results


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="规则变更统一预检（validate-only）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 汇总")
    args = parser.parse_args(argv)

    results = run_preflight()
    failed = [item["name"] for item in results if item["exit"] != 0]
    if args.json:
        print(json.dumps([
            {"name": item["name"], "exit": item["exit"],
             "elapsed": item["elapsed"]}
            for item in results
        ], ensure_ascii=False, indent=2))
    if failed:
        print("FAILED: %s" % ", ".join(failed))
        return 1
    print("ALL PASS (%d checks)" % len(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
