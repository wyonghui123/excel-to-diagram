"""测试用例资产 lint（TEST-EFF P0-2）

规范只写在文档里没人遵守，写进可执行检查才会。本脚本只读扫描
`meta/tests/`，把 P2-1 / P2-2 / P1-7 / P1-8 等优化中反复人工发现的问题
固化成检查项，每条 finding 都带「为什么」和「怎么改」。

默认检查（高信号，误报低）：
- syntax-error        文件无法被 AST 解析（该文件在 pytest 收集期会被跳过）
- duplicate-file      两个文件归一化后内容一致（v3.6 的整文件副本）
- duplicate-test-def  同名 test 函数跨文件出现（low 提示：迁移/模板测试常依赖模块级常量，
                       函数体一致也可能是对不同模块的同类验证，禁止自动合并）
- inline-sql          测试内直接用 execute("INSERT/UPDATE/...")，未走
                      factories/_raw_sql_bridge，会绕过 raw-SQL 守卫（P1-8）
- sleep               非注释的 time.sleep 忙等（P1-7，应改用轮询 helper）

`--strict` 追加（噪音较大，默认关闭）：
- missing-marker      缺 pytestmark
- no-assert           test_* 内既无 assert 也无断言 helper 调用
- direct-create-app   自行 create_app() 而非共享 app 工厂
- hardcoded-version-id 硬编码 version_id = 1

用法：
    python scripts/lint_tests.py
    python scripts/lint_tests.py --strict --json test_temp/lint.json
    python scripts/lint_tests.py --fail-on high     # 供 CI / 提交前门禁
    python scripts/lint_tests.py --fail-on high --baseline meta/tests/lint_baseline.json
                                                    # ratchet：存量冻结，只降不升
    python scripts/lint_tests.py --write-baseline meta/tests/lint_baseline.json

退出码：0 正常；1 存在 >= --fail-on 级别的问题；2 参数/路径错误。
"""

import argparse
import ast
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SQL_RE = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|"
    r"CREATE\s+(?:TABLE|INDEX|VIEW)|ALTER\s+TABLE|DROP\s+(?:TABLE|INDEX|VIEW))\b",
    re.IGNORECASE,
)
# 与 conftest._RAW_SQL_PATTERN 对齐：只有 DML 会被 raw-SQL 守卫整文件 skip
DML_RE = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", re.IGNORECASE)
SQL_METHODS = {
    "execute", "executescript", "executemany", "execute_many",
    "query", "execute_query", "raw",
}
VERSION_ID_RE = re.compile(r"\bversion_id\s*=\s*1(?!\d)")

SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1, "info": 0}

CHECKS = {
    "syntax-error": ("high", "文件无法解析，pytest 收集期会整文件跳过"),
    "duplicate-file": ("high", "整文件与另一文件内容重复，覆盖等价"),
    "class-not-test": ("high", "含 test_* 方法但类名不以 Test 开头（且非 TestCase），pytest 永不收集"),
    "weak-status-assert": ("high", "断言接受 >=500 状态码，服务端错误会被判通过"),
    "duplicate-test-def": ("low", "同名 test 函数跨文件出现；函数体一致也需先确认模块级依赖是否相同"),
    "inline-sql": ("high", "内联 DML 绕过 raw-SQL 守卫，DB 隔离会静默失效"),
    "inline-ddl": ("info", "内联 DDL 建临时表（raw-SQL 守卫不拦，仅提示）"),
    "sleep": ("medium", "sleep 忙等，慢机器上会假失败"),
    "missing-marker": ("low", "缺 pytestmark，无法按层筛选"),
    "no-assert": ("medium", "test_* 内没有任何断言"),
    "direct-create-app": ("low", "自行 create_app() 绕过共享工厂/预热"),
    "hardcoded-version-id": ("low", "硬编码 version_id = 1"),
}


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _literal_text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
    return None


def _call_has_sql(call):
    for arg in list(call.args) + [kw.value for kw in call.keywords]:
        text = _literal_text(arg)
        if text and SQL_RE.search(text):
            return True
    return False


def _calls_names(node):
    names = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            name = _dotted(sub.func)
            if name:
                names.add(name.rsplit(".", 1)[-1])
    return names


def _asserting_helpers(tree):
    """本文件内直接或间接含断言的函数名（含类方法）。

    测试常把断言封装进本地 helper（如 `_expect_rule` 里 pytest.raises + assert），
    调用该 helper 的用例已经断言，不应判为 no-assert。
    """
    funcs = defaultdict(list)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[node.name].append(node)
    helpers = {name for name, nodes in funcs.items()
               if any(_has_assertion(n) for n in nodes)}
    changed = True
    while changed:
        changed = False
        for name, nodes in funcs.items():
            if name in helpers:
                continue
            if any(_calls_names(n) & helpers for n in nodes):
                helpers.add(name)
                changed = True
    return helpers


def _has_assertion(func_node, helpers=frozenset()):
    own = func_node.name
    for node in ast.walk(func_node):
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.With):
            # with pytest.raises(...): 本身就是断言（期望抛异常）
            for item in node.items:
                ctx = item.context_expr
                if isinstance(ctx, ast.Call):
                    name = _dotted(ctx.func)
                    if name.rsplit(".", 1)[-1] in ("raises", "warns", "deprecated_call"):
                        return True
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            last = name.rsplit(".", 1)[-1]
            if last.startswith("assert") or last in ("fail", "expect", "raises", "warns"):
                return True
            if last != own and last in helpers:
                return True
        if isinstance(node, ast.Attribute) and node.attr.startswith("assert"):
            return True
    return False


def _is_fixture(node):
    for deco in getattr(node, "decorator_list", []):
        target = deco.func if isinstance(deco, ast.Call) else deco
        if _dotted(target).rsplit(".", 1)[-1] == "fixture":
            return True
    return False


def _loop_body_ranges(tree):
    """循环体行号区间：循环内的 sleep 是轮询/退避，不算忙等。"""
    ranges = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)) and node.body:
            end = max((n.end_lineno or n.lineno) for n in node.body)
            ranges.append((node.body[0].lineno, end))
    return ranges


def _in_ranges(line, ranges):
    return any(lo <= line <= hi for lo, hi in ranges)


def _normalized_hash(text):
    body = "\n".join(
        line.rstrip() for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class Finding:
    __slots__ = ("path", "line", "code", "message")

    def __init__(self, path, line, code, message):
        self.path = path
        self.line = line
        self.code = code
        self.message = message

    def to_dict(self):
        severity, _ = CHECKS.get(self.code, ("low", ""))
        return {
            "path": self.path, "line": self.line, "code": self.code,
            "severity": severity, "message": self.message,
        }


def collect_files(root, include_conftest=False):
    files = []
    for path in sorted(root.rglob("test_*.py")):
        if "__pycache__" in path.parts or "shared" in path.parts:
            continue
        files.append(path)
    if include_conftest:
        for path in sorted(root.rglob("conftest.py")):
            if "__pycache__" not in path.parts:
                files.append(path)
    return files


def scan(files, strict=False):
    findings = []
    test_defs = defaultdict(list)
    content_hash = defaultdict(list)
    total_test_defs = 0

    for path in files:
        rel = path.relative_to(REPO_ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            findings.append(Finding(rel, 0, "syntax-error", f"读取失败: {exc}"))
            continue

        content_hash[_normalized_hash(text)].append(rel)
        allow_raw_sql = "ALLOW_RAW_SQL" in text
        allow_sleep = "ALLOW_SLEEP" in text
        has_shared_app = "get_shared_app" in text or "shared" in text
        has_marker = False

        try:
            tree = ast.parse(text, filename=str(path))
        except SyntaxError as exc:
            findings.append(Finding(
                rel, exc.lineno or 0, "syntax-error",
                f"{exc.msg}（该文件在收集期会被整文件跳过）"))
            continue

        if any(
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "pytestmark"
                    for t in node.targets)
            for node in tree.body
        ):
            has_marker = True

        # 嵌套在测试函数内部、名字以 test 开头的局部函数不是测试用例（常见于装饰器验证）
        nested_ids = set()
        for outer in ast.walk(tree):
            if isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(outer):
                    if inner is not outer and isinstance(
                            inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        nested_ids.add(id(inner))

        all_test_defs = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test")
            and id(node) not in nested_ids
            and not _is_fixture(node)
        ]
        total_test_defs += len(all_test_defs)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name.startswith("test"):
                body = list(node.body)
                if body and isinstance(body[0], ast.Expr) \
                        and isinstance(getattr(body[0], "value", None), ast.Constant) \
                        and isinstance(body[0].value.value, str):
                    body = body[1:]  # 忽略 docstring
                sig = ast.dump(ast.Module(body=body, type_ignores=[]))
                test_defs[node.name].append((rel, node.lineno, sig))
        if strict:
            helpers = _asserting_helpers(tree)
            for node in all_test_defs:
                if not _has_assertion(node, helpers):
                    findings.append(Finding(
                        rel, node.lineno, "no-assert",
                        f"{node.name} 内没有 assert / 断言 helper"))

        loop_ranges = _loop_body_ranges(tree)

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _dotted(node.func)
            if not name:
                continue
            last = name.rsplit(".", 1)[-1]

            if last in SQL_METHODS:
                sql_text = ""
                for arg in list(node.args) + [kw.value for kw in node.keywords]:
                    text_arg = _literal_text(arg)
                    if text_arg and SQL_RE.search(text_arg):
                        sql_text = text_arg
                        break
                if sql_text and DML_RE.search(sql_text):
                    # 只有 DML 会被 raw-SQL 守卫 skip；文件已声明 ALLOW_RAW_SQL 视为已放行
                    if not allow_raw_sql:
                        snippet = " ".join(sql_text.split())[:60]
                        findings.append(Finding(
                            rel, node.lineno, "inline-sql",
                            f"{name}() 内联 DML「{snippet}」；改用 factories/"
                            "_raw_sql_bridge，或文件头加 ALLOW_RAW_SQL + 理由"))
                elif sql_text:
                    # 仅 DDL（测试自建临时表）：守卫不拦，降为 info 提示
                    snippet = " ".join(sql_text.split())[:60]
                    findings.append(Finding(
                        rel, node.lineno, "inline-ddl",
                        f"{name}() 内联 DDL「{snippet}」（测试侧建表，守卫不拦）"))

            if last == "sleep" and not allow_sleep \
                    and not _in_ranges(node.lineno, loop_ranges):
                findings.append(Finding(
                    rel, node.lineno, "sleep",
                    "用 shared/polling.wait_until 替代固定 sleep（慢机器假失败）；"
                    "确需固定延迟（TTL/性能采样）时在文件头加 ALLOW_SLEEP + 理由"))

            if strict and last == "create_app" and not has_shared_app \
                    and all_test_defs:
                findings.append(Finding(
                    rel, node.lineno, "direct-create-app",
                    "改用共享 app 工厂；自建 app 会绕过守卫预热"))

        # 弱断言: assert x.status_code in [... >=500 ...]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assert):
                continue
            for sub in ast.walk(node.test):
                if not isinstance(sub, ast.Compare):
                    continue
                if len(sub.ops) != 1 or not isinstance(sub.ops[0], ast.In):
                    continue
                left = sub.left
                if not (isinstance(left, ast.Attribute) and left.attr == "status_code"):
                    continue
                comparators = sub.comparators[0]
                if not isinstance(comparators, (ast.List, ast.Tuple, ast.Set)):
                    continue
                codes = [
                    e.value for e in comparators.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, int)
                ]
                if any(c >= 500 for c in codes):
                    findings.append(Finding(
                        rel, sub.lineno, "weak-status-assert",
                        f"可接受 5xx {sorted(codes)}；服务端错误会被判通过"))

        # 类名不以 Test 开头（且非 unittest.TestCase）→ pytest 永不收集
        for node in tree.body:
            if not isinstance(node, ast.ClassDef) or node.name.startswith("Test"):
                continue
            methods = [
                m for m in node.body
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                and m.name.startswith("test") and not _is_fixture(m)
            ]
            if not methods:
                continue
            # 定义了 __init__ 的类 pytest 无法收集（会告警），常见于手工编排脚本，
            # 改名成 Test* 也不会被收集，故不算"静默漏测"。
            if any(isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and m.name == "__init__" for m in node.body):
                continue
            bases = {_dotted(b).rsplit(".", 1)[-1] for b in node.bases}
            if "TestCase" in bases:
                continue  # unittest.TestCase 子类不受 python_classes 限制
            findings.append(Finding(
                rel, node.lineno, "class-not-test",
                f"{node.name} 含 {len(methods)} 个 test_*，类名不以 Test 开头 → 永不收集"))

        if strict and not has_marker and path.name != "conftest.py" and all_test_defs:
            findings.append(Finding(
                rel, 0, "missing-marker", "模块级无 pytestmark"))
        if strict:
            for lineno, line in enumerate(text.splitlines(), 1):
                if VERSION_ID_RE.search(line):
                    findings.append(Finding(
                        rel, lineno, "hardcoded-version-id",
                        "不要硬编码 version_id=1，用工厂/真实版本号"))

    for digest, paths in content_hash.items():
        if len(paths) >= 2:
            for rel in paths:
                others = [p for p in paths if p != rel]
                findings.append(Finding(
                    rel, 0, "duplicate-file",
                    f"与 {', '.join(others[:2])} 内容一致（净行哈希相同）"))

    for name, locations in test_defs.items():
        files_with_name = {loc[0] for loc in locations}
        if len(files_with_name) < 2:
            continue
        identical = len({loc[2] for loc in locations}) == 1
        hint = "函数体一致" if identical else "函数体不同"
        for rel, lineno, _sig in locations:
            others = sorted(f for f in files_with_name if f != rel)
            findings.append(Finding(
                rel, lineno, "duplicate-test-def",
                f"{name} 同名（{hint}），另见 {', '.join(others[:2])}；"
                "迁移/模板测试可能依赖模块级常量，确认前不要合并"))
    return findings, len(files), total_test_defs


def report(findings, file_count, test_count, max_detail, as_json):
    findings = sorted(
        findings,
        key=lambda f: (-SEVERITY_RANK.get(CHECKS.get(f.code, ("low",))[0], 0),
                       f.code, f.path, f.line),
    )
    payload = {
        "summary": {
            "files": file_count, "test_defs": test_count,
            "total": len(findings),
            "by_code": {
                code: sum(1 for f in findings if f.code == code)
                for code in sorted({f.code for f in findings})
            },
        },
        "findings": [f.to_dict() for f in findings],
    }
    if as_json:
        as_json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON 已写入 {as_json}")

    print(f"== 测试用例资产 lint == 扫描 {file_count} 文件 / "
          f"{test_count} 个 test_* 函数（含类方法）")
    grouped = defaultdict(list)
    for finding in findings:
        grouped[finding.code].append(finding)
    if not grouped:
        print("未发现问题")
    for code in sorted(grouped, key=lambda c: (-SEVERITY_RANK.get(
            CHECKS.get(c, ("low",))[0], 0), c)):
        severity, why = CHECKS.get(code, ("low", ""))
        items = grouped[code]
        print(f"\n[{severity}] {code}  {len(items)} 处 —— {why}")
        for finding in items[:max_detail]:
            loc = f"{finding.path}:{finding.line}" if finding.line else finding.path
            print(f"  {loc}  {finding.message}")
        if len(items) > max_detail:
            print(f"  ... 其余 {len(items) - max_detail} 处见 --json")

    counts = defaultdict(int)
    for finding in findings:
        counts[CHECKS.get(finding.code, ("low",))[0]] += 1
    print("\n汇总: " + " ".join(
        f"{level}={counts.get(level, 0)}" for level in ("high", "medium", "low")))
    return findings


def _severity_of(code):
    """检查项的严重级（未登记按 low）。"""
    return SEVERITY_RANK.get(CHECKS.get(code, ("low", ""))[0], 1)


def _count_key(finding):
    """ratchet 计数键：按 (检查项, 文件) 计数。

    不用行号做键：行号会随无关改动漂移，导致基线天天失效；
    按文件级计数只要求「同一文件同一类问题不得变多」，实现「只降不升」且稳定。
    """
    return f"{finding.code}|{finding.path}"


def load_baseline_counts(path):
    """读取 ratchet 基线 counts；路径相对 REPO_ROOT 解析，缺失即报错。"""
    p = Path(path)
    if not p.is_absolute():
        p = REPO_ROOT / p
    if not p.exists():
        raise SystemExit(f"ratchet 基线不存在: {p}（先跑 --write-baseline 生成）")
    data = json.loads(p.read_text(encoding="utf-8"))
    counts = data.get("counts", data) if isinstance(data, dict) else None
    if not isinstance(counts, dict):
        raise SystemExit(f"ratchet 基线格式非法: {p}")
    return {str(k): int(v) for k, v in counts.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description="测试用例资产 lint（只读）")
    parser.add_argument("--root", default=None, help="扫描根目录，默认 meta/tests")
    parser.add_argument("--strict", action="store_true",
                        help="追加 marker/断言/自建 app 等噪音较大的检查")
    parser.add_argument("--include-conftest", action="store_true")
    parser.add_argument("--max-detail", type=int, default=10)
    parser.add_argument("--json", default=None, help="完整结果写入 JSON 文件")
    parser.add_argument("--fail-on", default="none",
                        choices=["none", "low", "medium", "high"],
                        help="存在该级别及以上问题时退出码 1")
    parser.add_argument("--baseline", default=None,
                        help="ratchet 基线 JSON：存量问题按 (code|file) 计数冻结，"
                             "新增或计数增加才阻断")
    parser.add_argument("--write-baseline", default=None,
                        help="把当前扫描结果写成 ratchet 基线 JSON 后退出")
    args = parser.parse_args(argv)

    root = (Path(args.root) if args.root else REPO_ROOT / "meta" / "tests").resolve()
    if not root.exists():
        print(f"扫描根目录不存在: {root}", file=sys.stderr)
        return 2

    files = collect_files(root, args.include_conftest)
    findings, file_count, test_count = scan(files, strict=args.strict)
    json_path = Path(args.json) if args.json else None
    report(findings, file_count, test_count, args.max_detail, json_path)

    if args.write_baseline:
        counts = defaultdict(int)
        for finding in findings:
            counts[_count_key(finding)] += 1
        out = Path(args.write_baseline)
        if not out.is_absolute():
            out = REPO_ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "schema_version": 1,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "note": "ratchet 基线（只降不升）：按 code|file 计数冻结存量问题，"
                    "新增或计数增加即阻断；不追踪行号（行号随无关改动漂移）",
            "counts": dict(sorted(counts.items())),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nratchet 基线已写入 {out}（{len(counts)} 条计数）")
        return 0

    if args.fail_on != "none":
        threshold = SEVERITY_RANK[args.fail_on]
        blocking = [f for f in findings if _severity_of(f.code) >= threshold]
        if args.baseline:
            remaining = defaultdict(int, load_baseline_counts(args.baseline))
            new_findings = []
            for finding in blocking:
                key = _count_key(finding)
                if remaining.get(key, 0) > 0:
                    remaining[key] -= 1
                else:
                    new_findings.append(finding)
            if new_findings:
                print(f"\n门禁失败(ratchet): {len(new_findings)} 处 >= {args.fail_on} 超出基线")
                for finding in new_findings[:args.max_detail]:
                    print(f"  {finding.path}:{finding.line} [{finding.code}] {finding.message}")
                if len(new_findings) > args.max_detail:
                    print(f"  ... 其余 {len(new_findings) - args.max_detail} 处见 --json")
                print("  修好后无需改基线；若确实要放宽，用 --write-baseline 重新生成并 review diff")
                return 1
            print(f"\n门禁通过(ratchet): {len(blocking)} 处存量问题均不高于基线")
            return 0
        if blocking:
            print(f"\n门禁失败: {len(blocking)} 处 >= {args.fail_on}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())