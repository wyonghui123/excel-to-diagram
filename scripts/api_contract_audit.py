#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""API 契约计数审计（静态近似，v5.68）

背景：``meta/api`` 是薄转发层，行覆盖 ROI 低（COVERAGE_BASELINE「域级差异化目标」
给 api 的口径是「每端点 ≥1 条 2xx + ≥1 条 4xx」）。本脚本把这条原则落成可复算的数字：
静态枚举路由 → 静态扫描测试里的 client 调用 → 输出「有 2xx / 有 4xx / 无测试」计数。

**明确局限**：这是静态启发式，不是运行时探针。
  · 只识别测试里的字符串字面量路径（``client.get('/api/bo/x')``），拼接/变量路径会漏；
  · 4xx 判定 = 同一测试函数体内出现 `assert ... ==/in 4xx` 或 `status_code ==/in 4xx`
    的显式状态断言（不再把函数体里任意 4xx 数字当断言）；
  · 不同 blueprint 前缀相同的路由会合并计数。
需要运行时证据时，用 ``test.py --all`` 的 trace 或另行加探针，不要拿本脚本的数字当行覆盖。

用法::

    python scripts/api_contract_audit.py                 # 汇总 + 写 test_temp/api_contract_audit.md
    python scripts/api_contract_audit.py --top 30        # 追加未覆盖端点清单
    python scripts/api_contract_audit.py --json          # 只输出 JSON
    python scripts/api_contract_audit.py --missing       # 只列未覆盖端点
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "meta" / "api"
TEST_ROOT = ROOT / "meta" / "tests"
OUT_DIR = ROOT / "test_temp"

ROUTE_DECORATOR = re.compile(
    r"@(?P<bp>\w+)\.(?P<kind>route|get|post|put|patch|delete)\(\s*"
    r"(?P<quote>['\"])(?P<rule>[^'\"]*)(?P=quote)(?P<rest>.*?)\)",
    re.DOTALL,
)
BLUEPRINT_PREFIX = re.compile(
    r"(?P<bp>\w+)\s*=\s*Blueprint\([^)]*?url_prefix\s*=\s*['\"](?P<prefix>[^'\"]*)['\"]",
    re.DOTALL,
)
METHODS_LIST = re.compile(r"methods\s*=\s*\[([^\]]*)\]")
METHOD_LITERAL = re.compile(r"['\"]([A-Za-z]+)['\"]")
FUNC_DEF = re.compile(r"^(?P<indent>\s*)def\s+(?P<name>\w+)\(", re.MULTILINE)
TEST_CALL = re.compile(
    r"client\.(?P<method>get|post|put|patch|delete|open)\(\s*f?(?P<quote>['\"])(?P<path>[^'\"]*)(?P=quote)"
)
CLIENT_KWARG = re.compile(
    r"client\.\w+\([^)]*?method\s*=\s*['\"](?P<method>[A-Za-z]+)['\"]", re.DOTALL
)
# [D14-15] 4xx 判定只认显式状态断言，避免函数体里任意 400/404 数字被误判
ERROR_STATUS = re.compile(
    r"(?:assert[^\n]*?(?:\b==|\b!=|\bin\s*[\[\(])|\bstatus_code\s*(?:==|!=|\bin\s*[\[\(])?)"
    r"[^\n0-9]{0,20}\b(400|401|403|404|409|422)\b"
)

KIND_TO_METHOD = {
    "get": ["GET"],
    "post": ["POST"],
    "put": ["PUT"],
    "patch": ["PATCH"],
    "delete": ["DELETE"],
}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _enclosing_function(text: str, index: int) -> str:
    name = "<module>"
    for match in FUNC_DEF.finditer(text):
        if match.start() > index:
            break
        name = match.group("name")
    return name


def _global_prefixes(api_root: Path) -> dict:
    """全局蓝图前缀表：部分文件把 Blueprint 定义在别处，按变量名兜底解析。"""
    mapping: dict = {}
    for path in sorted(api_root.rglob("*.py")):
        text = _read(path)
        for match in BLUEPRINT_PREFIX.finditer(text):
            mapping.setdefault(match.group("bp"), match.group("prefix"))
    return mapping


def collect_routes(api_root: Path = API_ROOT) -> list[dict]:
    routes = []
    global_prefixes = _global_prefixes(api_root)
    for path in sorted(api_root.rglob("*.py")):
        text = _read(path)
        if not text:
            continue
        prefixes = {m.group("bp"): m.group("prefix") for m in BLUEPRINT_PREFIX.finditer(text)}
        rel = path.relative_to(ROOT).as_posix()
        for match in ROUTE_DECORATOR.finditer(text):
            bp = match.group("bp")
            prefix = prefixes.get(bp) or global_prefixes.get(bp, "")
            rule = match.group("rule")
            full = "/" + "/".join(p.strip("/") for p in (prefix, rule) if p and p != "/")
            if full == "/":
                full = "/"
            methods = KIND_TO_METHOD.get(match.group("kind"))
            if match.group("kind") == "route":
                methods_match = METHODS_LIST.search(match.group("rest"))
                methods = [m.upper() for m in METHOD_LITERAL.findall(methods_match.group(1))] \
                    if methods_match else ["GET"]
            for method in methods or ["GET"]:
                routes.append({
                    "method": method,
                    "rule": full,
                    "file": rel,
                    "line": _line_of(text, match.start()),
                    "function": _enclosing_function(text, match.start()),
                })
    return routes


def rule_to_regex(rule: str) -> re.Pattern:
    pattern = ""
    for chunk in re.split(r"(<[^>]+>)", rule):
        if chunk.startswith("<") and chunk.endswith(">"):
            pattern += r"[^/]+"
        else:
            pattern += re.escape(chunk)
    return re.compile(r"^" + pattern + r"/?$")


def collect_test_calls(test_root: Path = TEST_ROOT) -> list[dict]:
    calls = []
    for path in sorted(test_root.rglob("test_*.py")):
        text = _read(path)
        if not text:
            continue
        rel = path.relative_to(ROOT).as_posix()
        function_bodies = _function_bodies(text)
        for match in TEST_CALL.finditer(text):
            method = match.group("method").upper()
            if method == "OPEN":
                kwarg = CLIENT_KWARG.match(text, match.start())
                method = (kwarg.group("method").upper() if kwarg else "GET")
            calls.append({
                "method": method,
                "path": match.group("path"),
                "file": rel,
                "line": _line_of(text, match.start()),
                "function": _enclosing_function(text, match.start()),
                "error_statuses": sorted(function_bodies.get(_enclosing_function(text, match.start()), set()),
                                         key=int),
            })
    return calls


def _function_bodies(text: str) -> dict:
    """函数名 → 该函数体内显式断言的 4xx 状态码集合。"""
    spans = []
    matches = list(FUNC_DEF.finditer(text))
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        spans.append((match.group("name"), text[match.start():end]))
    bodies: dict = {}
    for name, body in spans:
        codes = set(ERROR_STATUS.findall(body))
        if name in bodies:
            bodies[name] |= codes
        else:
            bodies[name] = codes
    return bodies


def audit(routes: list[dict], calls: list[dict]) -> dict:
    compiled = [((route["method"], route["rule"], route["file"], route["line"]),
                 rule_to_regex(route["rule"])) for route in routes]
    hits: dict = {key: {"calls": 0, "with_4xx": 0} for key, _ in compiled}
    unmatched = 0
    for call in calls:
        matched = [key for (key, pattern) in compiled
                   if key[0] == call["method"] and pattern.match(call["path"])]
        if not matched:
            unmatched += 1
            continue
        for key in matched:
            hits[key]["calls"] += 1
            if call["error_statuses"]:
                hits[key]["with_4xx"] += 1

    rows = []
    for route in routes:
        key = (route["method"], route["rule"], route["file"], route["line"])
        stat = hits[key]
        rows.append({**route, "calls": stat["calls"], "with_4xx": stat["with_4xx"]})

    by_module: dict = {}
    for row in rows:
        bucket = by_module.setdefault(row["file"], {"endpoints": 0, "hit": 0, "with_4xx": 0})
        bucket["endpoints"] += 1
        if row["calls"]:
            bucket["hit"] += 1
        if row["with_4xx"]:
            bucket["with_4xx"] += 1

    return {
        "endpoints": len(rows),
        "hit": sum(1 for r in rows if r["calls"]),
        "with_4xx": sum(1 for r in rows if r["with_4xx"]),
        "unmatched_calls": unmatched,
        "test_calls": len(calls),
        "by_module": by_module,
        "rows": rows,
    }


def _pct(part: int, total: int) -> str:
    return f"{100.0 * part / total:.1f}%" if total else "n/a"


def render_markdown(result: dict, top: int) -> str:
    lines = [
        "### API 契约计数（静态近似）",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 端点总数（method × rule） | {result['endpoints']} |",
        f"| 有测试调用 | {result['hit']}（{_pct(result['hit'], result['endpoints'])}） |",
        f"| 有 4xx 断言 | {result['with_4xx']}（{_pct(result['with_4xx'], result['endpoints'])}） |",
        f"| 测试里的 client 调用 | {result['test_calls']}（未匹配到路由 {result['unmatched_calls']}） |",
        "",
        "| 模块 | 端点 | 有调用 | 有 4xx |",
        "|---|--:|--:|--:|",
    ]
    for module, bucket in sorted(result["by_module"].items(),
                                 key=lambda kv: kv[1]["endpoints"] - kv[1]["hit"], reverse=True):
        lines.append(f"| `{module}` | {bucket['endpoints']} | {bucket['hit']} | {bucket['with_4xx']} |")

    missing = [row for row in result["rows"] if not row["calls"]]
    if missing:
        lines += ["", f"#### 未覆盖端点（前 {min(top, len(missing))} / {len(missing)} 条）", "",
                  "| METHOD | rule | 位置 |", "|---|---|---|"]
        for row in missing[:top]:
            lines.append(f"| {row['method']} | `{row['rule']}` | `{row['file']}:{row['line']}` |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="API 契约计数审计（静态近似）")
    parser.add_argument("--top", type=int, default=20, help="未覆盖端点清单条数（默认 20）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--missing", action="store_true", help="只列未覆盖端点")
    parser.add_argument("--no-write", action="store_true", help="不写 test_temp 报告")
    args = parser.parse_args(argv)

    result = audit(collect_routes(), collect_test_calls())

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.missing:
        missing = [r for r in result["rows"] if not r["calls"]]
        for row in missing[:args.top]:
            print(f"{row['method']:6} {row['rule']:60} {row['file']}:{row['line']}")
        print(f"总计未覆盖 {len(missing)} / {result['endpoints']}")
        return 0

    markdown = render_markdown(result, args.top)
    print(markdown)
    if not args.no_write:
        OUT_DIR.mkdir(exist_ok=True)
        target = OUT_DIR / "api_contract_audit.md"
        target.write_text(markdown, encoding="utf-8")
        print(f"[AUDIT] 报告: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
