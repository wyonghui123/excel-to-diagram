#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试文件 DB 中性化门禁（spec §4.4 D2）。

单文件串联：lint（零容忍）→ SQLite 实跑 → PG 实跑 → skip 判定；
CI `backend-pg-changed` 通过 `--changed <base> --db pg --skip-sqlite --no-lint`
选择改动且 ready 的测试文件并在 PG 上实跑。

用法：
    python scripts/check_test_neutral.py --file meta/tests/.../test_x.py
    python scripts/check_test_neutral.py --file <path> --db sqlite
    python scripts/check_test_neutral.py --changed <base> --db pg --skip-sqlite \
        --no-lint --list-only --github-output "$GITHUB_OUTPUT"
    python scripts/check_test_neutral.py --changed <base> --db pg --skip-sqlite \
        --no-lint --require-pg --json test_temp/pg_changed.json

退出码：0 通过；1 lint 违规 / 测试失败 / skip 违规；2 环境或参数问题
（缺 PG_TEST_DSN、路径非法、runner 无法启动）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TESTS_ROOT = (REPO_ROOT / "meta" / "tests").resolve()
SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3}
_TOTAL_RE = re.compile(
    r"Total:\s+(\d+)\s+\(P=(\d+),\s+F=(\d+),\s+E=(\d+),\s+S=(\d+)\)")
_TOKEN_RE = re.compile(
    r"(\d+)\s+(passed|failed|errors?|skipped|deselected|collected)\b")


def _ready_files():
    """返回 TEST_READY_FILES['pg'] 对应的 manifest ready 文件集合（relpath）。"""
    from meta.core import backend_manifests as _manifests
    from meta.core.backend_contracts import BACKEND_PG
    return {str(p).replace("\\", "/") for p in _manifests.ready_test_files(BACKEND_PG)}


def _excluded_files():
    from meta.core import backend_manifests as _manifests
    from meta.core.backend_contracts import BACKEND_PG
    excluded = set()
    for entry in _manifests.excluded_tests(BACKEND_PG):
        test = entry.get("test") or entry.get("file") or ""
        if test:
            excluded.add(test.split("::", 1)[0].replace("\\", "/"))
    return excluded


def select_changed(base):
    """git diff base...HEAD 的改动测试文件 ∩ PG ready 白名单（排除 excluded）。"""
    try:
        out = subprocess.run(
            ["git", "diff", "--name-only", "--diff-filter=AMR",
             "%s...HEAD" % base],
            cwd=str(REPO_ROOT), capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        print("[changed] git 命令失败: %s" % exc, file=sys.stderr)
        return None
    ready = _ready_files()
    excluded = _excluded_files()
    selected = []
    for line in out.splitlines():
        rel = line.strip().replace("\\", "/")
        if not rel.startswith("meta/tests/"):
            continue
        if not rel.endswith(".py") or not Path(rel).name.startswith("test_"):
            continue
        if rel not in ready or rel in excluded:
            continue
        if rel not in selected:
            selected.append(rel)
    return sorted(selected)


def _write_github_output(path, files):
    text = "files=%s\ncount=%d\n" % (" ".join(files), len(files))
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    except OSError as exc:
        print("[github-output] 写入失败: %s" % exc, file=sys.stderr)
        return False
    return True


def _parse_runner(stdout):
    """从 test_entry.py 输出解析 collected/passed/failed/skipped/deselected。"""
    stats = {
        "collected": 0, "passed": 0, "failed": 0, "skipped": 0,
        "deselected": 0,
    }
    match = None
    for match in _TOTAL_RE.finditer(stdout or ""):
        pass
    if match:
        stats["collected"] = int(match.group(1))
        stats["passed"] = int(match.group(2))
        stats["failed"] = int(match.group(3)) + int(match.group(4))
        stats["skipped"] = int(match.group(5))
    tokens = {}
    for count, name in _TOKEN_RE.findall(stdout or ""):
        name = "failed" if name in ("error", "errors") else name
        tokens[name] = int(count)
    if "deselected" in tokens:
        stats["deselected"] = tokens["deselected"]
    if not match:
        stats["passed"] = tokens.get("passed", 0)
        stats["failed"] = tokens.get("failed", 0)
        stats["skipped"] = tokens.get("skipped", 0)
        stats["collected"] = tokens.get(
            "collected", stats["passed"] + stats["failed"] + stats["skipped"]
            + stats["deselected"])
    return stats


def _resolve_target(raw):
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (REPO_ROOT / raw) if (REPO_ROOT / raw).exists() else Path(raw)
    return candidate.resolve()


def _run_lint(path_rel):
    """步骤 1：lint_tests.py --files（零容忍）。返回 (violations, findings, rc)。"""
    fd, tmp_path = tempfile.mkstemp(suffix=".json", prefix="neutral_lint_")
    os.close(fd)
    cmd = [
        sys.executable, str(REPO_ROOT / "scripts" / "lint_tests.py"),
        "--files", path_rel, "--sqlite-patterns", "--fail-on", "medium",
        "--json", tmp_path,
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=str(REPO_ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, [], "启动 lint 失败: %s" % exc
    findings = []
    try:
        with open(tmp_path, encoding="utf-8") as handle:
            payload = json.load(handle)
        findings = payload.get("findings", [])
    except (OSError, ValueError):
        findings = []
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    violations = [
        f for f in findings
        if SEVERITY_RANK.get(f.get("severity", "low"), 1) >= SEVERITY_RANK["medium"]
    ]
    if proc.returncode == 2:
        return None, findings, (proc.stderr or proc.stdout).strip()
    if proc.returncode != 0 and not violations:
        violations = findings
    return violations, findings, None


def _run_backend(path_rel, backend, timeout):
    """步骤 2/3：调用 test_entry.py --file <path> --db <backend>。"""
    env = os.environ.copy()
    env["TEST_ENTRY"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cmd = [
        sys.executable, str(REPO_ROOT / "scripts" / "test_entry.py"),
        "--file", path_rel, "--db", backend,
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=str(REPO_ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        stats = {"collected": 0, "passed": 0, "failed": 0, "skipped": 0,
                 "deselected": 0}
        return dict(stats, exit=-1), "timeout after %ss" % timeout
    except OSError as exc:
        return None, "启动 test_entry 失败: %s" % exc
    stats = _parse_runner(proc.stdout)
    stats["exit"] = proc.returncode
    tail = (proc.stdout or "")[-2000:]
    return stats, tail


def _skip_verdicts(backend, stats):
    """步骤 4：skip 判定。返回 (violations, warnings)。"""
    violations = []
    warnings = []
    if stats is None:
        return violations, warnings
    if stats.get("collected", 0) == 0:
        violations.append("%s: collected == 0" % backend)
    if stats.get("passed", 0) == 0 and stats.get("skipped", 0) > 0:
        violations.append("module-level-skip (%s: passed=0 skipped=%d)"
                          % (backend, stats["skipped"]))
    if (stats.get("collected", 0) > 0
            and stats.get("deselected", 0) == stats["collected"]):
        violations.append("all-deselected (%s: deselected=%d == collected=%d)"
                          % (backend, stats["deselected"], stats["collected"]))
    if stats.get("skipped", 0) > 0 and stats.get("passed", 0) > 0:
        warnings.append("[WARN] partial skip (%s: passed=%d skipped=%d)"
                        % (backend, stats["passed"], stats["skipped"]))
    return violations, warnings


def check_one(path_rel, args):
    """检查单个测试文件，返回 (record, exit_code)。"""
    record = {
        "file": path_rel,
        "lint": {"violations": 0, "findings": []},
        "sqlite": None,
        "pg": None,
        "verdict": "pass",
        "reasons": [],
    }
    reasons = record["reasons"]

    ready = _ready_files()
    if path_rel not in ready:
        print("[WARN] %s 不在 TEST_READY_FILES['pg']，先登记再提交" % path_rel)

    # 步骤 1：lint
    if not args.no_lint:
        violations, findings, error = _run_lint(path_rel)
        record["lint"] = {"violations": len(violations or []), "findings": findings}
        if error:
            record["verdict"] = "env"
            reasons.append("lint: %s" % error)
            return record, 2
        if violations:
            record["verdict"] = "fail"
            for finding in violations[:10]:
                reasons.append("lint: %s %s:%s %s" % (
                    finding.get("code"), finding.get("path"),
                    finding.get("line"), finding.get("message")))
            print("[LINT] %s: %d 处违规" % (path_rel, len(violations)))
            return record, 1

    # 步骤 2：SQLite
    run_sqlite = (args.db in ("both", "sqlite")) and not args.skip_sqlite
    run_pg = args.db in ("both", "pg")

    def _run(backend):
        stats, tail = _run_backend(path_rel, backend, args.timeout)
        if stats is None:
            record["verdict"] = "env"
            reasons.append("%s: %s" % (backend, tail))
            return 2
        record[backend] = stats
        print("[%s] %s: collected=%s passed=%s failed=%s skipped=%s exit=%s" % (
            backend.upper(), path_rel, stats.get("collected"), stats.get("passed"),
            stats.get("failed"), stats.get("skipped"), stats.get("exit")))
        violations, warnings = _skip_verdicts(backend, stats)
        for warning in warnings:
            print(warning)
        if violations:
            record["verdict"] = "fail"
            reasons.extend(violations)
        if stats.get("exit", 0) != 0:
            record["verdict"] = "fail"
            reasons.append("%s: test runner exit=%s" % (backend, stats.get("exit")))
        return None

    if run_sqlite:
        rc = _run("sqlite")
        if rc is not None:
            return record, rc

    if run_pg:
        from meta.core.backend_contracts import BACKEND_PG, get_profile
        env_constants = get_profile(BACKEND_PG).env_constants
        dsn_env_names = (
            env_constants['test_dsn'], env_constants['test_dsn_alias'])
        if not any(os.environ.get(name) for name in dsn_env_names):
            print("PG 未验证，不得宣称双后端通过")
            record["verdict"] = "env"
            reasons.append("pg: 缺 %s（PG 未验证）" % env_constants['test_dsn'])
            return record, 2
        rc = _run("pg")
        if rc is not None:
            return record, rc

    return record, (1 if record["verdict"] == "fail" else 0)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="测试文件 DB 中性化门禁：lint → sqlite → pg → skip 判定")
    parser.add_argument("--file", action="append", default=None, metavar="PATH",
                        help="待检查测试文件（可重复 --file）")
    parser.add_argument("--changed", metavar="BASE", default=None,
                        help="选择 git diff BASE...HEAD 中改动的 PG ready 测试文件")
    parser.add_argument("--db", choices=["both", "sqlite", "pg"], default="both",
                        help="运行的后端（默认 both）")
    parser.add_argument("--no-lint", action="store_true", help="跳过步骤 1 lint")
    parser.add_argument("--require-pg", action="store_true",
                        help="缺 PG_TEST_DSN 时 exit 2（默认同样 exit 2，仅语义显式化）")
    parser.add_argument("--skip-sqlite", action="store_true", help="只跑 PG（CI 场景）")
    parser.add_argument("--timeout", type=int, default=300, metavar="SEC",
                        help="单次后端运行超时秒数（默认 300）")
    parser.add_argument("--json", dest="json_path", default=None, metavar="PATH",
                        help="结果落盘 JSON 文件")
    parser.add_argument("--list-only", action="store_true",
                        help="仅做 --changed 选择并写 GITHUB_OUTPUT，不执行测试")
    parser.add_argument("--github-output", default=None, metavar="PATH",
                        help="写 files=/count= 到 GITHUB_OUTPUT")
    args = parser.parse_args(argv)

    # 选择待检文件
    if args.changed:
        selected = select_changed(args.changed)
        if selected is None:
            return 2
        print("[changed] 相对 %s 的改动 PG ready 测试文件: %d 个" % (
            args.changed, len(selected)))
        for rel in selected:
            print("  " + rel)
        if args.github_output and not _write_github_output(args.github_output, selected):
            return 2
        if args.list_only:
            print("count=%d files=%s" % (len(selected), " ".join(selected)))
            return 0
        if not selected:
            print("[changed] 无改动 ready 测试文件，跳过")
            return 0
        targets = selected
    elif args.file:
        targets = []
        for raw in args.file:
            resolved = _resolve_target(raw)
            try:
                rel = resolved.relative_to(TESTS_ROOT).as_posix()
            except ValueError:
                print("路径必须位于 meta/tests/: %s" % raw, file=sys.stderr)
                return 2
            if not resolved.name.startswith("test_") or resolved.suffix != ".py":
                print("只接受 test_*.py: %s" % raw, file=sys.stderr)
                return 2
            if not resolved.is_file():
                print("文件不存在: %s" % raw, file=sys.stderr)
                return 2
            targets.append("meta/tests/" + rel)
    else:
        print("必须指定 --file <path> 或 --changed <base>", file=sys.stderr)
        return 2

    records = []
    worst = 0
    for rel in targets:
        record, rc = check_one(rel, args)
        records.append(record)
        worst = max(worst, rc)
        print("[VERDICT] %s → %s (exit %d)" % (rel, record["verdict"], rc))

    if args.json_path:
        if len(records) == 1:
            payload = records[0]
        else:
            payload = {
                "schema_version": 1,
                "files": records,
                "verdict": "fail" if worst == 1 else (
                    "env" if worst == 2 else "pass"),
                "reasons": [r for rec in records for r in rec["reasons"]],
            }
        out = Path(args.json_path)
        if not out.is_absolute():
            out = REPO_ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print("[JSON] 结果写入 %s" % out)

    return worst


if __name__ == "__main__":
    raise SystemExit(main())
