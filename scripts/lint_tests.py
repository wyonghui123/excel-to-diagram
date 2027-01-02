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

新增用例规范（[TEST-EFF P1]，默认开启，改的是「新写用例的默认姿势」）：
- skip-without-reason      skip 未写 reason（无法区分环境缺省与逃避）
- assert-return-only       test_* 用 return 返回结果，pytest 丢弃返回值 = 没断言
- status-only-assert       成功路径只断言 2xx 状态码、无任何字段断言（4xx/5xx 拒绝类
                           只断状态码属标准写法，不判）
- data-volume-fixture      用例内 range>=500 / page_size>=1000（慢且不增信息量）
- template-header-literal  断言里写死 3 个以上中文字面量表头（模板演进即假失败/假绿）
- quarantine-entry-incomplete / quarantine-expired
                       meta/tests/quarantine.json 每条必须有 owner + expires_at，
                       过期即 high（债务必须有主、有期限）

数据准备（[DATA-PREP P0]，均为提示级，不阻断）：
- local-db-builder        文件内自建测试库 helper（make_db/init_db…），应改用 `db` fixture
- duplicate-fixture-def   本地重复定义通用 fixture（ds/conn/api_client…），应改用
                          meta/tests/shared/fixtures
- raw-insert-in-test      已声明 ALLOW_RAW_SQL 的用例仍直接写 DML 造数（放行≠推荐）
- fixed-literal-code      创建 payload 写死 code（负向用例可保留，正向造数用工厂唯一标识）

风格与脚手架（[TEST-QUALITY P0]）：
- testcase-class          unittest.TestCase 子类（medium）：不能按参数注入 db/工厂
                          fixture，只能自建脚手架；新用例改用模块级 test_*。确需
                          unittest 断言接口（subTest/setUpClass）时文件头加
                          ALLOW_TESTCASE + 理由
- sys-path-hack           模块级改写 sys.path（low）：pytest 已把仓库根注入 sys.path，
                          手写 insert 说明 import 路径假设本身有问题
- setup-swallow-except    setup 类 helper（setup_*/_ensure_*/_seed_* 等，清理语义除外）
                          的 except 未重新抛出（medium）：前置失败被吞后用例假绿；
                          确需容错时文件头加 ALLOW_SWALLOW_EXCEPT + 理由
- raises-broad            pytest.raises(Exception/BaseException) 未收窄（medium）：
                          TypeError/AttributeError 也会被当作预期错误放行；确需兜底时
                          文件头加 ALLOW_BROAD_RAISES + 理由
- real-db-dependency      测试直连开发库 architecture.db（medium）：数据漂移/并发写入
                          会导致假通过或顺序依赖；改用 db fixture 或 tmp_path 快照，
                          确需只读时文件头加 ALLOW_REAL_DB + 理由
- status-any               期望状态码集合 >=4 且同时含 2xx 与 4xx/5xx（low）：成功、
                          无权限、参数错都算过，用例只剩「服务没崩」；按用例拆成
                          单码或参数化；确需宽松时文件头加 ALLOW_WIDE_STATUS + 理由

登记口径（[DB 中性化 P0]）：
- unregistered-new-test  新增 test_*.py 默认登记 meta/core/backend_test_registry.py 的
                          TEST_READY_FILES['pg']（双后端可跑）；SQLITE_ONLY_TESTS 已清零冻结
                          （2027-01-02），重开须评审协议；登记后运行
                          python scripts/gen_backend_manifests.py --write 生成 manifest

`--strict` 追加（噪音较大，默认关闭）：
- missing-marker      缺 pytestmark
- no-assert           test_* 内既无 assert 也无断言 helper 调用
- direct-create-app   自行 create_app() 而非共享 app 工厂
- hardcoded-version-id 硬编码 version_id = 1
- no-error-path       文件内只有 2xx 断言，无 4xx/异常路径（info 提示，不阻断）

用法：
    python scripts/lint_tests.py
    python scripts/lint_tests.py --strict --json test_temp/lint.json
    python scripts/lint_tests.py --fail-on high     # 供 CI / 提交前门禁
    python scripts/lint_tests.py --fail-on high --baseline meta/tests/lint_baseline.json
                                                    # ratchet：存量冻结，只降不升
    python scripts/lint_tests.py --changed --baseline meta/tests/lint_baseline.json \
        --fail-on medium                            # 只判本次改动文件里的新增问题
                                                    # （pre-commit / PR 增量门禁用）
    python scripts/lint_tests.py --files <path> --sqlite-patterns --fail-on medium
                                                    # 单文件零容忍自检（不读 lint_baseline.json；
                                                    # check_test_neutral.py / pre-commit 复用）
    python scripts/lint_tests.py --write-baseline meta/tests/lint_baseline.json

退出码：0 正常；1 存在 >= --fail-on 级别的问题；2 参数/路径错误。
"""

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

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
# [TEST-EFF P1] 数据量与模板表头的判定阈值 / 中文字面量
DATA_RANGE_LIMIT = 500
DATA_PAGE_SIZE_LIMIT = 1000
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
# 模板表头语境：断言附近出现这些词才按「表头字面量」判，否则是配置值/参数列表
HEADER_HINT_RE = re.compile(
    r"header|title|titles|columns|sections|sheet|表头", re.IGNORECASE)
QUARANTINE_FILE = REPO_ROOT / "meta" / "tests" / "quarantine.json"
# [DATA-PREP P0] 造数口径：自建库 helper 名 / 通用 fixture 名 / 创建类调用名
LOCAL_DB_BUILDER_RE = re.compile(
    r"^_?(?:make|build|create|init|setup)_?(?:test_?)?db(?:_\w+)?$", re.IGNORECASE)
CANONICAL_FIXTURES = frozenset({
    "ds", "conn", "data_source", "api_client", "admin_headers",
    "client", "app", "service", "db_path", "db",
})
CREATE_METHODS = frozenset({
    "post", "put", "create", "create_object", "bulk_create", "insert", "add",
})
# [TEST-QUALITY P0] 风格 / 脚手架口径
# [TEST-QUALITY P1] setup 类 helper：失败被吞 → 用例假绿
SETUP_HELPER_RE = re.compile(
    r"^(setUp|setUpClass|setUpModule|setUpTestData|setup|"
    r"_?(ensure|prepare|seed|init|bootstrap|provision)(_\w+)?$)"
)
CLEANUP_HINT_RE = re.compile(r"(cleanup|teardown|tearDown|_drop|_remove|_delete|_purge)")
BEST_EFFORT_RE = re.compile(r"IF (NOT )?EXISTS", re.I)
BEST_EFFORT_NAME_RE = re.compile(r"(CREATE|DDL|ALTER|DROP)", re.I)
LOG_METHODS = frozenset({
    "debug", "info", "warning", "warn", "error", "exception", "critical", "print",
})
SYS_PATH_CALLS = frozenset({
    "sys.path.insert", "sys.path.append", "path.insert", "path.append",
})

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
    "data-volume-fixture": ("high", "测试里造大体积数据（range>=500 / page_size>=1000），慢且不增加信息量"),
    "skip-without-reason": ("medium", "skip 没写 reason，后人无法判断是环境缺省还是逃避"),
    "assert-return-only": ("medium", "test_* 用 return 返回结果，pytest 不校验返回值，等于没断言"),
    "status-only-assert": ("medium", "成功路径只断言 2xx、无字段断言，写库丢字段/单位换算/默认值覆盖发现不了"),
    "template-header-literal": ("low", "模板表头写死字面量，模板演进后要么假失败要么假绿"),
    "quarantine-entry-incomplete": ("medium", "quarantine 条目缺 nodeid/category/reason/owner/expires_at，债务无人认领"),
    "quarantine-expired": ("high", "quarantine 条目已过隔离期，必须修复、重新登记或删除"),
    "missing-marker": ("low", "缺 pytestmark，无法按层筛选"),
    "no-assert": ("medium", "test_* 内没有任何断言"),
    "direct-create-app": ("low", "自行 create_app() 绕过共享工厂/预热"),
    "hardcoded-version-id": ("low", "硬编码 version_id = 1"),
    "no-error-path": ("info", "文件内只有 2xx 断言，无 4xx/异常路径（提示）"),
    "local-db-builder": ("info", "测试内自建库 helper：改用 conftest 的 db fixture（真实 schema + 每用例隔离）"),
    "duplicate-fixture-def": ("low", "本地重复定义通用 fixture（ds/conn/api_client…）：改用 shared/fixtures"),
    "raw-insert-in-test": ("low", "已声明 ALLOW_RAW_SQL 的用例仍直接写 DML 造数：放行≠推荐"),
    "fixed-literal-code": ("low", "创建 payload 写死 code：负向用例可保留，正向造数用工厂唯一标识"),
    "testcase-class": ("medium", "unittest.TestCase 子类：无法按参数注入 fixture（db/工厂），新用例用模块级 test_*"),
    "sys-path-hack": ("low", "模块级改写 sys.path：pytest 已注入仓库根，手写路径说明 import 假设有问题"),
    "setup-swallow-except": ("medium", "setup 类 helper 的 except 未重新抛出：前置失败被吞后用例假绿"),
    "raises-broad": ("medium", "pytest.raises(Exception) 未收窄异常类型：真实缺陷也会被当作预期错误放行"),
    "real-db-dependency": ("medium", "测试直连开发库 architecture.db：数据漂移/并发写入导致假通过或顺序依赖"),
    "status-any": ("low", "期望状态码集合 >=4 且跨 2xx/4xx：成功与失败都算通过，用例失去判别力"),
    "sqlite-only-pattern": (
        "medium",
        "SQLite 专有测试写法（sqlite3 直连/PRAGMA/sqlite_master/AUTOINCREMENT/:memory:/"
        "datetime('now')/IFNULL( 等，清单见 SQLITE_ONLY_PATTERNS）：非 SQLite 后端不可运行；"
        "确为方言翻译类测试时文件头加结构化豁免头："
        "# ALLOW_SQLITE_SYNTAX: reason=…; owner=…; expires=YYYY-MM-DD; ref=…"
        "（裸头只保护 lint_sqlite_allow_baseline.json 冻结的存量命中）",
    ),
    "sqlite-allow-header-malformed": (
        "medium",
        "ALLOW_SQLITE_SYNTAX 结构化豁免头字段不全或格式非法："
        "必须写全 reason/owner/expires/ref 且 expires 为合法 YYYY-MM-DD",
    ),
    "sqlite-allow-header-expired": (
        "high",
        "ALLOW_SQLITE_SYNTAX 结构化豁免头已过 expires 期限：必须改中性写法或重新评审并更新到期日",
    ),
    "sqlite-allow-header-orphan-ref": (
        "medium",
        "ALLOW_SQLITE_SYNTAX 结构化豁免头 ref 指向的文件/符号不存在：豁免失去追踪依据",
    ),
    "unregistered-new-test": (
        "high",
        "新增测试文件未登记 PG 白名单：登记到 meta/core/backend_test_registry.py 的 "
        "TEST_READY_FILES['pg']（默认，双后端可跑），并运行 "
        "python scripts/gen_backend_manifests.py --write 生成 manifest；"
        "SQLITE_ONLY_TESTS 已清零冻结（2027-01-02，新增需评审协议，见 spec §4.1 A4）；"
        "写完用 python scripts/check_test_neutral.py --file <路径> 验证双后端",
    ),
}


ALLOW_HEADER_RE = re.compile(
    r"^\s*#\s*ALLOW_SQLITE_SYNTAX\s*:\s*(?P<meta>.+?)\s*$", re.MULTILINE)
ALLOW_FIELD_RE = re.compile(
    r"(?P<k>reason|owner|expires|ref)\s*=\s*(?P<v>[^;]+?)\s*(?:;|$)")
ALLOW_HEADER_MAX_LINE = 30
SQLITE_ALLOW_BASELINE_DEFAULT = REPO_ROOT / "meta" / "tests" / "lint_sqlite_allow_baseline.json"


def _manifest_excluded_patterns():
    """按已注册后端 manifest 聚合 excluded_patterns（按 id 去重）。"""
    from meta.core import backend_manifests as _manifests
    from meta.core import db_backends as _db

    patterns = []
    seen = set()
    for backend in _db.list_backends():
        for pattern in _manifests.excluded_patterns(backend):
            pattern_id = pattern.get("id")
            if pattern_id in seen:
                continue
            seen.add(pattern_id)
            patterns.append(pattern)
    return patterns


def _sqlite_pattern_all_hits(text):
    """按 manifest excluded_patterns 扫描文本，逐行回报全部命中。

    返回 [(lineno, pattern_id, reason, severity)]；severity 取 pattern.severity，
    缺省 medium（D-2：新增条目可先 low 观察）。
    """
    results = []
    lines = text.splitlines()
    for pattern in _manifest_excluded_patterns():
        pattern_re = re.compile(pattern["regex"])
        severity = pattern.get("severity") or "medium"
        for idx, line in enumerate(lines, 1):
            if pattern_re.search(line):
                results.append((idx, pattern["id"], pattern["reason"], severity))
    results.sort(key=lambda item: (item[0], item[1]))
    return results


def _sqlite_only_pattern_hits(text):
    """[P1-7] 每个模式只回报首个命中行（兼容旧调用方）。"""
    results = []
    seen = set()
    for lineno, pattern_id, reason, severity in _sqlite_pattern_all_hits(text):
        if pattern_id in seen:
            continue
        seen.add(pattern_id)
        results.append((lineno, pattern_id, reason, severity))
    return results


def _header_zone_lines(text):
    """结构化豁免头允许出现的位置：文件前 30 行内且早于首个 def/class。"""
    lines = text.splitlines()[:ALLOW_HEADER_MAX_LINE]
    zone = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith(("def ", "class ", "async def ")):
            break
        zone.append(line)
    return zone


def _symbol_exists(rel_file, symbol):
    """ref 带 `::` 时校验目标符号存在（顶层函数/类/方法/赋值）。"""
    import ast as _ast
    target = REPO_ROOT / rel_file
    if not target.is_file():
        return False
    try:
        tree = _ast.parse(target.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return False
    parts = symbol.split(".")
    for part in parts:
        found = False
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef,
                                 _ast.ClassDef)) and node.name == part:
                found = True
                break
            if isinstance(node, _ast.Assign) and any(
                    isinstance(t, _ast.Name) and t.id == part for t in node.targets):
                found = True
                break
        if not found:
            return False
    return True


def _ref_exists(ref):
    """ref 校验：相对路径存在；带 `::` 时校验符号存在。"""
    ref_text = str(ref or "").strip()
    if not ref_text:
        return False
    if "::" in ref_text:
        rel_file, symbol = ref_text.split("::", 1)
        return bool(symbol.strip()) and _symbol_exists(rel_file.strip(), symbol.strip())
    return (REPO_ROOT / ref_text).is_file()


def _parse_allow_header(text, relpath=""):
    """解析文件头 ALLOW_SQLITE_SYNTAX 豁免声明。

    返回 dict：kind(none|bare|structured)、valid、meta、errors
    （errors 元素为 (code, message)，code ∈ malformed/expired/orphan-ref）。
    """
    info = {"kind": "none", "valid": False, "meta": {}, "errors": [], "line": 0}
    match = None
    for offset, line in enumerate(_header_zone_lines(text)):
        m = ALLOW_HEADER_RE.match(line)
        if m:
            match = (offset + 1, m)
            break
    if match is None:
        if "ALLOW_SQLITE_SYNTAX" in text:
            info["kind"] = "bare"
        return info

    lineno, m = match
    meta_raw = m.group("meta")
    meta = {}
    for fm in ALLOW_FIELD_RE.finditer(meta_raw):
        meta[fm.group("k")] = fm.group("v").strip()
    if not meta:
        # legacy 自由文本头（# ALLOW_SQLITE_SYNTAX: 中文理由，无 key=value 字段）→ 裸头
        info["kind"] = "bare"
        info["line"] = lineno
        return info
    info["kind"] = "structured"
    info["line"] = lineno
    info["meta"] = meta

    missing = [key for key in ("reason", "owner", "expires", "ref") if not meta.get(key)]
    if missing:
        info["errors"].append((
            "malformed",
            "结构化豁免头缺字段 %s（需 reason/owner/expires/ref）" % ", ".join(missing)))
    expires = meta.get("expires")
    if expires:
        try:
            expires_on = date.fromisoformat(expires)
        except ValueError:
            info["errors"].append((
                "malformed", "expires=%s 非法，需 YYYY-MM-DD" % expires))
        else:
            if expires_on < date.today():
                info["errors"].append((
                    "expired",
                    "豁免头已于 %s 到期（owner=%s）——改中性写法或重新评审并更新到期日"
                    % (expires, meta.get("owner") or "?")))
    ref = meta.get("ref")
    if ref and not _ref_exists(ref):
        info["errors"].append((
            "orphan-ref", "ref=%s 指向的文件/符号不存在" % ref))
    info["valid"] = not info["errors"]
    return info


def load_sqlite_allow_baseline(path=None):
    """读取裸头存量命中基线；缺失/损坏返回空 dict（fail-open 让命中照常上报）。"""
    target = Path(path) if path else SQLITE_ALLOW_BASELINE_DEFAULT
    if not target.is_absolute():
        target = REPO_ROOT / target
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    result = {}
    for rel, counts in files.items():
        if isinstance(counts, dict):
            result[str(rel)] = {str(k): int(v) for k, v in counts.items()}
    return result


def _sqlite_pattern_findings(text, rel, baseline_counts=None):
    """按豁免头状态产生 sqlite-only-pattern 命中（含裸头计数棘轮）。"""
    findings = []
    hits = _sqlite_pattern_all_hits(text)
    allow = _parse_allow_header(text, rel)
    allowed = allow["kind"] == "structured" and allow["valid"]
    if allowed:
        return findings
    remaining = dict(baseline_counts or {})
    for lineno, pattern_id, reason, severity in hits:
        if allow["kind"] == "bare":
            quota = remaining.get(pattern_id, 0)
            if quota > 0:
                remaining[pattern_id] = quota - 1
                continue
        findings.append(Finding(
            rel, lineno, "sqlite-only-pattern",
            f"{pattern_id}: {reason}（非 SQLite 后端模式 lint）",
            severity=severity))
    return findings


def _write_sqlite_allow_baseline(args, root):
    """生成裸头命中基线（只收录含裸头且命中 > 0 的文件）；默认拒绝抬高计数。"""
    target = Path(args.write_sqlite_allow_baseline)
    if not target.is_absolute():
        target = REPO_ROOT / target
    first_time = not target.is_file()
    existing = load_sqlite_allow_baseline(target)
    files = {}
    for path in collect_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        allow = _parse_allow_header(text)
        if allow["kind"] != "bare":
            continue
        counts = defaultdict(int)
        for _lineno, pattern_id, _reason, _severity in _sqlite_pattern_all_hits(text):
            counts[pattern_id] += 1
        if counts:
            rel = path.relative_to(REPO_ROOT).as_posix()
            files[rel] = dict(sorted(counts.items()))
    raised = []
    for rel, counts in sorted(files.items()):
        old = existing.get(rel, {})
        for pid, count in counts.items():
            if count > old.get(pid, 0):
                raised.append(f"{rel}:{pid} {old.get(pid, 0)} -> {count}")
    if raised and not first_time:
        if not args.allow_raise:
            print("裸头基线只降不升：以下计数被抬高，需显式 --allow-raise --reason '…' 才允许",
                  file=sys.stderr)
            for item in raised[:50]:
                print(f"  [RAISE-DENIED] {item}", file=sys.stderr)
            return 2
        for item in raised:
            print(f"[RAISE] {item}（reason={args.reason or '<未填写>'}）")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        "schema_version": 1,
        "snapshot_date": date.today().isoformat(),
        "policy": "only_decrease",
        "note": "裸头 ALLOW_SQLITE_SYNTAX 文件存量命中计数：只保护基线内命中，新增命中即报 sqlite-only-pattern",
        "files": dict(sorted(files.items())),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"裸头命中基线已写入 {target}（{len(files)} 文件）")
    return 0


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
    __slots__ = ("path", "line", "code", "message", "severity")

    def __init__(self, path, line, code, message, severity=None):
        self.path = path
        self.line = line
        self.code = code
        self.message = message
        self.severity = severity

    def to_dict(self):
        severity = self.severity or CHECKS.get(self.code, ("low", ""))[0]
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


def _walk_own(node):
    """遍历用例自身的语句树，不进入嵌套函数/lambda（那是 helper，不是本用例的断言面）。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield child
        yield from _walk_own(child)


def _const_int(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, int) \
            and not isinstance(node.value, bool):
        return node.value
    return None


def _skip_findings(tree):
    """skip 未写 reason 的行号：`pytest.skip()` 无消息、`mark.skip/skipif` 无 reason 参数。"""
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # 无参装饰器写法 @pytest.mark.skip（不是 Call，单独判一次）
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Attribute) \
                        and _dotted(decorator).rsplit(".", 1)[-1] in ("skip", "skipif"):
                    lines.append(decorator.lineno)
            continue
        if not isinstance(node, ast.Call):
            continue
        last = _dotted(node.func).rsplit(".", 1)[-1]
        if last not in ("skip", "skipif"):
            continue
        if "reason" in {kw.arg for kw in node.keywords}:
            continue
        if last == "skip" and any(
            isinstance(arg, ast.Constant) and isinstance(arg.value, str)
            and arg.value.strip() for arg in node.args
        ):
            continue  # pytest.skip('原因') 已写明原因
        lines.append(node.lineno)
    return lines


def _large_data_calls(test_node):
    """用例内的大数据量调用：range(>=500) / page_size|limit>=1000。"""
    hits = []
    for node in _walk_own(test_node):
        if not isinstance(node, ast.Call):
            continue
        if _dotted(node.func).rsplit(".", 1)[-1] == "range":
            values = [_const_int(arg) for arg in node.args]
            biggest = max((v for v in values if v is not None), default=None)
            if biggest is not None and biggest >= DATA_RANGE_LIMIT:
                hits.append((node.lineno, f"range({biggest})"))
        for kw in node.keywords:
            if kw.arg not in ("page_size", "limit", "pageSize"):
                continue
            value = _const_int(kw.value)
            if value is not None and value >= DATA_PAGE_SIZE_LIMIT:
                hits.append((node.lineno, f"{kw.arg}={value}"))
    return hits


def _return_values(test_node):
    """用例内 `return <非 None>` 的行号（pytest 丢弃返回值，断言等于没写）。"""
    lines = []
    for node in _walk_own(test_node):
        if not isinstance(node, ast.Return) or node.value is None:
            continue
        if isinstance(node.value, ast.Constant) and node.value.value is None:
            continue
        lines.append(node.lineno)
    return lines


def _local_db_builders(tree):
    """自建测试库 helper（`make_db` / `_build_test_db` …）且体内确有建库动作。"""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not LOCAL_DB_BUILDER_RE.match(node.name):
            continue
        calls = {
            _dotted(sub.func).rsplit(".", 1)[-1]
            for sub in ast.walk(node) if isinstance(sub, ast.Call)
        }
        creates_table = any(
            isinstance(sub, ast.Constant) and isinstance(sub.value, str)
            and "CREATE TABLE" in sub.value.upper()
            for sub in ast.walk(node)
        )
        if calls & {"connect", "executescript", "create_app"} or creates_table:
            hits.append((node.lineno, node.name))
    return hits


def _duplicate_fixture_defs(tree):
    """文件内重复定义通用 fixture（ds/conn/api_client…）的行号。"""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name in CANONICAL_FIXTURES and _is_fixture(node):
            hits.append((node.lineno, node.name))
    return hits


def _raw_inserts(test_node):
    """用例体内直接执行 DML 的首处（每用例最多 1 条，避免同一 helper 刷屏）。"""
    for node in _walk_own(test_node):
        if not isinstance(node, ast.Call):
            continue
        if _dotted(node.func).rsplit(".", 1)[-1] not in SQL_METHODS:
            continue
        for arg in node.args:
            sql = _literal_text(arg)
            if sql and DML_RE.search(sql):
                return [(node.lineno, " ".join(sql.split())[:50])]
    return []


def _raw_insert_summary(test_nodes):
    """文件级汇总：返回 (首个命中行号, 涉及用例数, 首个 SQL 片段) 或 None。"""
    first = None
    cases = 0
    for test_node in test_nodes:
        hits = _raw_inserts(test_node)
        if not hits:
            continue
        cases += 1
        if first is None:
            first = hits[0]
    if first is None:
        return None
    return first[0], cases, first[1]


def _fixed_literal_codes(test_node):
    """创建类请求 payload 里写死的 code（负向用例合法，正向造数应唯一）。"""
    hits = []
    for node in _walk_own(test_node):
        if not isinstance(node, ast.Call):
            continue
        if _dotted(node.func).rsplit(".", 1)[-1].lower() not in CREATE_METHODS:
            continue
        payloads = [arg for arg in node.args if isinstance(arg, ast.Dict)]
        payloads += [kw.value for kw in node.keywords
                     if kw.arg in ("json", "data", "payload", "body")]
        for payload in payloads:
            if not isinstance(payload, ast.Dict):
                continue
            for key, value in zip(payload.keys, payload.values):
                if isinstance(key, ast.Constant) and key.value == "code" \
                        and isinstance(value, ast.Constant) \
                        and isinstance(value.value, str) and value.value.strip():
                    hits.append((node.lineno, value.value))
    return hits


def _testcase_classes(tree):
    """unittest.TestCase 子类（含 test 方法）的 (行号, 类名, test 方法数)。"""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {_dotted(b) for b in node.bases}
        if not any(b.rsplit(".", 1)[-1] == "TestCase" for b in bases):
            continue
        methods = [
            m for m in node.body
            if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
            and m.name.startswith("test") and not _is_fixture(m)
        ]
        if methods:
            hits.append((node.lineno, node.name, len(methods)))
    return hits


def _sys_path_hacks(tree):
    """模块级改写 sys.path 的行号（函数内的 import 兜底 hack 不判）。"""
    lines = []
    for node in tree.body:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and _dotted(sub.func) in SYS_PATH_CALLS:
                lines.append(sub.lineno)
    return sorted(lines)


def _setup_helpers(tree):
    """(函数, 行号上限, 类别)：setup 类 helper 全量判；fixture 只判 yield 前的准备段。"""
    helpers = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs = [node]
        elif isinstance(node, ast.ClassDef):
            funcs = [m for m in node.body
                     if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
        else:
            continue
        for func in funcs:
            decos = {
                _dotted(d.func if isinstance(d, ast.Call) else d).rsplit(".", 1)[-1]
                for d in func.decorator_list
            }
            is_setup = bool(SETUP_HELPER_RE.match(func.name)) \
                and not CLEANUP_HINT_RE.search(func.name)
            is_fixture = "fixture" in decos
            if not (is_setup or is_fixture):
                continue
            limit = _first_yield_line(func) if is_fixture else None
            helpers.append((func, limit, "setup" if is_setup else "fixture"))
    return helpers


def _first_yield_line(func_node):
    """fixture 内第一处 yield 的行号（之后是清理段，吞异常不算风险）。"""
    for node in ast.walk(func_node):
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return node.lineno
    return None


def _swallow_except_handlers(func_node, limit=None):
    """函数内「静默吞掉」的 except handler：(行号, 是否只有 pass/日志/空返回)。

    只判函数自身的语句树（不进嵌套类/函数），且只认「什么也没做」的 handler；
    有补偿调用（如 fallback 实现）视为有意降级，不报。
    """
    hits = []
    for sub in _walk_own_stmts(func_node):
        if not isinstance(sub, ast.Try):
            continue
        if limit is not None and sub.lineno > limit:
            continue
        if _best_effort_ddl(sub):
            continue  # 幂等 DDL（IF [NOT] EXISTS / CREATE_TABLE 等）：失败会在首次查询时显性暴露
        for handler in sub.handlers:
            if handler.type is not None and _dotted(handler.type).rsplit(".", 1)[-1] in (
                    "ImportError", "ModuleNotFoundError"):
                continue  # 可选依赖兜底
            if not _quiet_handler(handler):
                continue
            hits.append((handler.lineno, True))
    return hits


def _walk_own_stmts(node):
    """遍历自身语句树，不进嵌套函数/类/lambda。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield child
        yield from _walk_own_stmts(child)


def _best_effort_ddl(try_node):
    """try 内是幂等 DDL（字面量 IF [NOT] EXISTS 或 CREATE_TABLE 类常量名）。"""
    for node in ast.walk(try_node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and BEST_EFFORT_RE.search(node.value):
            return True
        if isinstance(node, ast.Name) and BEST_EFFORT_NAME_RE.search(node.id):
            return True
    return False


def _quiet_handler(handler):
    """handler 体只有 pass / 日志调用 / 空 return（真正的静默吞异常）。"""
    for stmt in handler.body:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Return) and stmt.value is None:
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) \
                and _dotted(stmt.value.func).rsplit(".", 1)[-1] in LOG_METHODS:
            continue
        return False
    return True


RAISES_SPECIFIC_RE = re.compile(r"\b(\w+)\.(code|error_code|value|message|args)\b")


def _validated_exc_names(tree):
    """模块内被断言过 .code/.value 等细节的异常变量名（含 with ... as exc 后置断言）。"""
    return {m.group(1) for n in ast.walk(tree) if isinstance(n, ast.Assert)
            for m in RAISES_SPECIFIC_RE.finditer(ast.unparse(n.test))}


def _raises_broad(tree):
    """pytest.raises(Exception/BaseException) 且未收窄、未校验错误细节的行号。"""
    validated = _validated_exc_names(tree)
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.With):
            continue
        for item in node.items:
            ctx = item.context_expr
            if not isinstance(ctx, ast.Call):
                continue
            if _dotted(ctx.func).rsplit(".", 1)[-1] != "raises" or not ctx.args:
                continue
            first = ctx.args[0]
            if not (isinstance(first, ast.Name) and first.id in ("Exception", "BaseException")):
                continue
            if "match" in {kw.arg for kw in ctx.keywords}:
                continue
            if isinstance(item.optional_vars, ast.Name) and item.optional_vars.id in validated:
                continue
            # with 块内断言了错误码/消息，说明已校验具体语义，不算「广撒网」
            if any(isinstance(n, ast.Assert) and RAISES_SPECIFIC_RE.search(ast.unparse(n.test))
                   for n in ast.walk(node)):
                continue
            hits.append(ctx.lineno)
    return hits


REAL_DB_NAME = "architecture.db"


def _contains_real_db(node):
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str)
               and REAL_DB_NAME in n.value for n in ast.walk(node))


def _real_db_connects(tree):
    """测试直接连接开发库 architecture.db 的调用行号（temp/快照路径豁免）。"""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _dotted(node.func).rsplit(".", 1)[-1] not in ("get_data_source", "connect"):
            continue
        args = list(node.args) + [kw.value for kw in node.keywords]
        for a in args:
            if not _contains_real_db(a):
                continue
            text = ast.unparse(a)
            if re.search(r"tmp|tempfile", text):
                break
            # 仅字面量或 __file__ 相对定位视为「硬编码开发库」；
            # fixture 提供的临时目录变量（如 Path(d) / "architecture.db"）豁免。
            if "__file__" not in text and not isinstance(a, ast.Constant):
                break
            hits.append(node.lineno)
            break
    return hits


WIDE_STATUS_MIN = 4
STATUS_EXPECT_ARGS = frozenset({
    "expected_status", "expected_codes", "expected_code", "allowed_status", "ok_status",
})
STATUS_HELPER_NAMES = frozenset({"assert_status_in", "assert_status", "assert_status_codes"})


def _wide_status_codes(node):
    """状态码字面量集合同时含 2xx 与 4xx/5xx 且 >=4 个时返回排序后的码表。"""
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return None
    codes = [e.value for e in node.elts
             if isinstance(e, ast.Constant) and isinstance(e.value, int)]
    if len(codes) != len(node.elts) or len(codes) < WIDE_STATUS_MIN:
        return None
    if not (any(200 <= c < 300 for c in codes) and any(400 <= c < 600 for c in codes)):
        return None
    return sorted(set(codes))


def _wide_status_sites(tree):
    """「任何结果都算过」的状态码集合：期望码关键字/断言 helper/常量定义。"""
    hits = []
    # 1) 模块级常量（可被多处复用）：只在定义处报一次
    for node in ast.walk(tree):
        value = None
        targets = []
        if isinstance(node, ast.Assign):
            value, targets = node.value, node.targets
        elif isinstance(node, ast.AnnAssign):
            value, targets = node.value, [node.target]
        codes = _wide_status_codes(value) if value is not None else None
        if not codes:
            continue
        for t in targets:
            if not isinstance(t, ast.Name):
                continue
            used = any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id == t.id
                       for n in ast.walk(tree))
            if used:
                hits.append((t.lineno, t.id, codes))
    # 2) expected_status=[...] / assert_status_in(resp, [...])
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _dotted(node.func).rsplit(".", 1)[-1]
        args = [kw.value for kw in node.keywords if kw.arg in STATUS_EXPECT_ARGS]
        if name in STATUS_HELPER_NAMES and len(node.args) >= 2:
            args.append(node.args[1])
        for a in args:
            codes = _wide_status_codes(a)
            if codes:
                hits.append((node.lineno, name, codes))
    # 3) 直接断言的状态码集合（含 5xx 的已由 weak-status-assert 报，这里不重复）
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        for sub in ast.walk(node.test):
            if not isinstance(sub, ast.Compare) or len(sub.ops) != 1:
                continue
            if not isinstance(sub.ops[0], ast.In):
                continue
            left = sub.left
            if not (isinstance(left, ast.Attribute) and left.attr == STATUS_TOKEN):
                continue
            codes = _wide_status_codes(sub.comparators[0])
            if codes and all(c < 500 for c in codes):
                hits.append((sub.lineno, "assert in", codes))
    return hits


STATUS_TOKEN = "status_code"
PAYLOAD_ATTRS = ("json", "data", "text", "content")
PAYLOAD_CALLS = ("json", "get_json", "get_data", "get", "len")
ASSERTION_HELPER_PREFIXES = ("assert", "expect", "check", "verify", "ensure", "should")
# 只校验状态码的断言 helper：它们本身不能算「校验了响应体」，否则
# `assert_status(resp, [200])` 这种最常见的偷懒写法会整片漏检。
STATUS_HELPER_NAMES = ("assert_status", "assert_status_code")


def _mentions_status(assert_node):
    for sub in ast.walk(assert_node.test):
        if isinstance(sub, ast.Attribute) and sub.attr == STATUS_TOKEN:
            return True
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) \
                and STATUS_TOKEN in sub.value:
            return True
    return False


def _asserts_payload(assert_node):
    """断言里是否校验了响应体/字段（Subscript、字符串比较、payload 属性或取数调用）。"""
    for sub in ast.walk(assert_node.test):
        if isinstance(sub, ast.Subscript):
            return True
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            return True
        if isinstance(sub, ast.Attribute) and sub.attr in PAYLOAD_ATTRS:
            return True
        if isinstance(sub, ast.Call) and _dotted(sub.func).rsplit(".", 1)[-1] in PAYLOAD_CALLS:
            return True
    return False


def _calls_assertion_helper(test_node, exclude=()):
    """调用本文件断言 helper（assert_* / _expect_* / check_* ...）等价于已断言。

    `exclude` 用于排除「只校验状态码」的 helper（见 STATUS_HELPER_NAMES）。
    """
    for sub in _walk_own(test_node):
        if not isinstance(sub, ast.Call):
            continue
        base = _dotted(sub.func).rsplit(".", 1)[-1].lstrip("_").lower()
        if base.startswith(ASSERTION_HELPER_PREFIXES) and base not in exclude:
            return True
    return False


def _status_contract(test_node):
    """判定「成功路径只断状态码」，并回报文件级「有无失败路径」线索。

    返回 (只断状态码的断言行号或 None, 是否断言了 status_code, 是否含失败路径)。
    4xx/5xx 拒绝类用例只断状态码是契约测试的标准写法，不在判定范围内。
    `assert resp.status_code == 200` 与 `assert_status(resp, [200])` 两种写法等价处理。
    """
    status_linenos = []
    ints = []
    payload = False
    has_error = False
    for node in _walk_own(test_node):
        if isinstance(node, ast.Assert):
            if _mentions_status(node):
                status_linenos.append(node.lineno)
                for sub in ast.walk(node.test):
                    if isinstance(sub, ast.Constant) \
                            and isinstance(sub.value, int) \
                            and not isinstance(sub.value, bool):
                        ints.append(sub.value)
                        if sub.value >= 400:
                            has_error = True
            if _asserts_payload(node):
                payload = True
        elif isinstance(node, ast.Call):
            name = _dotted(node.func).rsplit(".", 1)[-1].lstrip("_").lower()
            if name in ("raises", "warns", "deprecated_call"):
                has_error = True
            if name in STATUS_HELPER_NAMES:
                status_linenos.append(node.lineno)
                for arg in node.args[1:]:
                    for sub in ast.walk(arg):
                        if isinstance(sub, ast.Constant) \
                                and isinstance(sub.value, int) \
                                and not isinstance(sub.value, bool):
                            ints.append(sub.value)
                            if sub.value >= 400:
                                has_error = True
    has_status = bool(status_linenos)
    only = None
    if has_status and not payload \
            and not _calls_assertion_helper(test_node, exclude=STATUS_HELPER_NAMES):
        if any(200 <= value < 300 for value in ints) \
                and not any(value >= 400 for value in ints):
            only = status_linenos[0]
    return only, has_status, has_error


def _git_changed_files(base):
    """相对 `base` 有变更的文件（含未跟踪），返回 resolve 后的路径集合；失败返回 None。"""
    commands = [["git", "diff", "--name-only", "--diff-filter=AM", base]]
    if base == "HEAD":
        commands.append(["git", "ls-files", "--others", "--exclude-standard"])
    paths = set()
    for cmd in commands:
        try:
            out = subprocess.run(
                cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"[changed] git 命令失败（{cmd[-1]}）：{exc}", file=sys.stderr)
            return None
        for line in out.splitlines():
            if line.strip():
                paths.add((REPO_ROOT / line.strip()).resolve())
    return paths


def _git_added_files(base):
    """相对 `base` 新增的文件（含未跟踪），返回 resolve 后的路径集合；失败返回 None。"""
    commands = [["git", "diff", "--name-only", "--diff-filter=A", base]]
    if base == "HEAD":
        commands.append(["git", "ls-files", "--others", "--exclude-standard"])
    paths = set()
    for cmd in commands:
        try:
            out = subprocess.run(
                cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"[changed] git 命令失败（{cmd[-1]}）：{exc}", file=sys.stderr)
            return None
        for line in out.splitlines():
            if line.strip():
                paths.add((REPO_ROOT / line.strip()).resolve())
    return paths


def _registered_test_files():
    """已登记 PG 就绪 / excluded_tests 的测试文件集合（relpath 与 basename 均可匹配）。"""
    from meta.core import backend_manifests as _manifests
    from meta.core import db_backends as _db

    registered = set()
    entries = []
    for backend in _db.list_backends():
        entries.extend(_manifests.ready_test_files(backend))
        entries.extend(
            entry.get("test") or entry.get("file") or entry.get("path") or ""
            for entry in _manifests.excluded_tests(backend)
        )
    for entry in entries:
        if not isinstance(entry, str) or not entry:
            continue
        rel = entry.replace("\\", "/")
        rel_file = rel.split("::", 1)[0]
        for candidate in (rel, rel_file):
            registered.add(candidate)
            registered.add(Path(candidate).name)
    return registered


def _unregistered_new_test_findings(files, base=None):
    """测试文件必须登记 PG 白名单或 excluded_tests。

    base 为 None = 全量模式：校验全部传入文件（存量未登记由 ratchet baseline 冻结）；
    base 非 None = 增量模式：仅校验相对 base 新增的文件（不追溯存量）。
    命名以 test_ 开头但无 test_* 函数的辅助模块（如 meta/tests/test_db_support.py）
    不属于用例文件，不参与登记校验（否则 pre-commit --files 会拦住改辅助模块）。
    """
    added = None
    if base is not None:
        added = _git_added_files(base)
        if added is None:
            return []
    registered = _registered_test_files()
    findings = []
    for path in files:
        if added is not None and path.resolve() not in added:
            continue
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            body = ""
        if not re.search(r"^\s*(?:async\s+)?def\s+test_", body, re.M):
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel in registered or path.name in registered:
            continue
        findings.append(Finding(
            rel, 1, "unregistered-new-test",
            "测试文件未登记：登记到 meta/core/backend_test_registry.py 的 "
            "TEST_READY_FILES['pg']（默认，双后端可跑），并运行 "
            "python scripts/gen_backend_manifests.py --write 生成 manifest；"
            "SQLITE_ONLY_TESTS 已清零冻结（2027-01-02，新增需评审协议，见 spec §4.1 A4）；"
            "写完用 python scripts/check_test_neutral.py --file <路径> 验证双后端"))
    return findings


def _cjk_header_literals(tree, lines):
    """断言里与 3 个以上中文字面量列表比较的行号（模板表头写死）。

    只认「表头/分区标题」语境：附近源码出现 header/title/columns/sections/sheet
    等词才计入。否则 `params == ['%保密%', ...]`、`exemptions == ('骨架', ...)`
    这类配置值/参数列表会被误判成模板表头。
    """
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert):
            continue
        context = " ".join(
            lines[max(0, node.lineno - 6): (node.end_lineno or node.lineno)])
        if not HEADER_HINT_RE.search(context):
            continue
        for sub in ast.walk(node.test):
            if not isinstance(sub, ast.Compare):
                continue
            for comparator in sub.comparators:
                if not isinstance(comparator, (ast.List, ast.Tuple)):
                    continue
                strings = [
                    elt.value for elt in comparator.elts
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                ]
                cjk = [s for s in strings if CJK_RE.search(s)]
                if len(strings) >= 3 and len(cjk) >= 2:
                    hits.append((sub.lineno, strings[:4]))
    return hits


def scan_quarantine(path):
    """校验 quarantine 清单条目：字段齐全 + 未过期（债务必须有主、有期限）。"""
    findings = []
    rel = path.relative_to(REPO_ROOT).as_posix()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [Finding(rel, 0, "quarantine-entry-incomplete", f"清单不可读/非合法 JSON: {exc}")]
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return [Finding(rel, 0, "quarantine-entry-incomplete", "缺少 entries 列表")]
    today = date.today()
    for entry in entries:
        nodeid = entry.get("nodeid") or "<无 nodeid>"
        missing = [key for key in ("nodeid", "category", "reason", "owner", "expires_at")
                   if not entry.get(key)]
        if missing:
            findings.append(Finding(
                rel, 0, "quarantine-entry-incomplete",
                f"{nodeid}: 缺 {', '.join(missing)}（owner 写负责的 Agent/人，"
                "expires_at 写 YYYY-MM-DD）"))
        expires = str(entry.get("expires_at") or "")
        if not expires:
            continue
        try:
            expired_on = date.fromisoformat(expires)
        except ValueError:
            findings.append(Finding(
                rel, 0, "quarantine-entry-incomplete",
                f"{nodeid}: expires_at={expires} 非法，用 YYYY-MM-DD"))
            continue
        if expired_on < today:
            findings.append(Finding(
                rel, 0, "quarantine-expired",
                f"{nodeid}: 已于 {expires} 到期（owner={entry.get('owner')}）——"
                "修复后删除条目 / 重新登记新期限，不要续期了事"))
    return findings


def scan(files, strict=False, sqlite_patterns=False, sqlite_allow_baseline=None):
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
        allow_testcase = "ALLOW_TESTCASE" in text
        allow_swallow = "ALLOW_SWALLOW_EXCEPT" in text
        allow_broad = "ALLOW_BROAD_RAISES" in text
        allow_real_db = "ALLOW_REAL_DB" in text
        allow_wide = "ALLOW_WIDE_STATUS" in text
        has_shared_app = "get_shared_app" in text or "shared" in text
        has_marker = False

        if sqlite_patterns:
            allow = _parse_allow_header(text, rel)
            for error_code, error_msg in allow["errors"]:
                findings.append(Finding(
                    rel, allow.get("line") or 1,
                    "sqlite-allow-header-%s" % error_code,
                    (error_msg + "（结构化豁免头校验）")))
            findings.extend(_sqlite_pattern_findings(
                text, rel,
                (sqlite_allow_baseline or {}).get(rel) if allow["kind"] == "bare" else None))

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

        # pytest 只收集 Test* 类（python_classes = Test*）且不含 __init__ 的类；
        # 其余类里的 test_* 方法是手工编排脚本的步骤，return/无断言都不算漏测。
        uncollected_method_ids = set()
        for cls in ast.walk(tree):
            if not isinstance(cls, ast.ClassDef):
                continue
            bases = {_dotted(b).rsplit(".", 1)[-1] for b in cls.bases}
            collected = "TestCase" in bases or (
                cls.name.startswith("Test")
                and not any(
                    isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and m.name == "__init__" for m in cls.body)
            )
            if collected:
                continue
            for member in cls.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    uncollected_method_ids.add(id(member))

        all_test_defs = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test")
            and id(node) not in nested_ids
            and id(node) not in uncollected_method_ids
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
        # 间接继承 unittest.TestCase 的子类同样被 pytest 收集（如 XxxTest(Base)，Base(TestCase)）
        testcase_classes = set()
        _changed = True
        while _changed:
            _changed = False
            for node in tree.body:
                if not isinstance(node, ast.ClassDef) or node.name in testcase_classes:
                    continue
                bases = {_dotted(b).rsplit(".", 1)[-1] for b in node.bases}
                if "TestCase" in bases or bases & testcase_classes:
                    testcase_classes.add(node.name)
                    _changed = True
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
            if "TestCase" in bases or node.name in testcase_classes:
                continue  # unittest.TestCase 子类不受 python_classes 限制
            findings.append(Finding(
                rel, node.lineno, "class-not-test",
                f"{node.name} 含 {len(methods)} 个 test_*，类名不以 Test 开头 → 永不收集"))

        # ── [TEST-EFF P1] 新用例高频偏离：跳过无原因 / 只 return 不断言 / 大数据量 / 表头写死
        for lineno in _skip_findings(tree):
            findings.append(Finding(
                rel, lineno, "skip-without-reason",
                "skip 缺 reason：写清是缺环境、已知缺陷还是待实现，"
                "否则后人无法区分「环境缺省」与「逃避」"))

        allow_data_volume = "ALLOW_DATA_VOLUME" in text or "performance" in path.parts
        file_has_status = False
        file_has_error = False
        for test_node in all_test_defs:
            if not allow_data_volume:
                for lineno, what in _large_data_calls(test_node):
                    findings.append(Finding(
                        rel, lineno, "data-volume-fixture",
                        f"{test_node.name} 内 {what}：分页/枚举/列级行为与行数无关，"
                        "用最小必要数据；确需压测在文件头加 ALLOW_DATA_VOLUME + 理由"))
            for lineno in _return_values(test_node):
                findings.append(Finding(
                    rel, lineno, "assert-return-only",
                    f"{test_node.name} 用 return 返回结果，pytest 会丢弃返回值；改用 assert"))
            only_lineno, has_status, has_error = _status_contract(test_node)
            file_has_status = file_has_status or has_status
            file_has_error = file_has_error or has_error
            if only_lineno:
                findings.append(Finding(
                    rel, only_lineno, "status-only-assert",
                    f"{test_node.name} 只断言 2xx 状态码、无字段断言："
                    "创建/更新接口发现不了写库丢字段、单位换算、默认值覆盖；"
                    "至少断言 1 个字段，或改用 shared/assertions.assert_created_roundtrip"))

        for lineno, headers in _cjk_header_literals(tree, text.splitlines()):
            findings.append(Finding(
                rel, lineno, "template-header-literal",
                f"表头写死 {headers}：从模板定义读取再比对，"
                "否则模板演进后要么假失败、要么像「版本ID」那样假绿"))

        # ── [DATA-PREP P0] 造数：自建库 / 本地 fixture 副本 / 写死 code / 放行后的 raw DML
        for lineno, name in _local_db_builders(tree):
            findings.append(Finding(
                rel, lineno, "local-db-builder",
                f"{name}() 自建测试库：改用 conftest 的 db fixture（真实 schema + "
                "每用例隔离拷贝），确需特殊 schema 时上移到 conftest 并写明原因"))
        for lineno, name in _duplicate_fixture_defs(tree):
            findings.append(Finding(
                rel, lineno, "duplicate-fixture-def",
                f"本地重复定义 fixture {name}：改用 meta/tests/shared/fixtures 的同名 fixture，"
                "否则每种写法都会长出第 N 个隔离变体"))
        if allow_raw_sql and "migrations" not in path.parts:
            # 未声明放行的 DML 已由 inline-sql(high) 拦下，这里只提示「放行≠推荐」，
            # 每文件 1 条（否则单文件几十个用例各报一次，报告淹没成流水账）
            summary = _raw_insert_summary(all_test_defs)
            if summary:
                lineno, cases, snippet = summary
                findings.append(Finding(
                    rel, lineno, "raw-insert-in-test",
                    f"{cases} 个用例直接写 SQL 造数（首个「{snippet}」）：已声明 ALLOW_RAW_SQL，"
                    "但优先用 factories 或 db fixture 的 ds.insert"))
        for test_node in all_test_defs:
            for lineno, code_value in _fixed_literal_codes(test_node):
                findings.append(Finding(
                    rel, lineno, "fixed-literal-code",
                    f"{test_node.name} 造数写死 code='{code_value}'："
                    "负向用例可保留，正向造数用工厂唯一标识，避免并发/重跑冲突"))

        # ── [TEST-QUALITY P0] 风格 / 脚手架：unittest 子类 / 手改 sys.path
        if not allow_testcase:
            for lineno, cls_name, method_count in _testcase_classes(tree):
                findings.append(Finding(
                    rel, lineno, "testcase-class",
                    f"{cls_name} 是 unittest.TestCase 子类（{method_count} 个 test 方法）："
                    "fixture 只能按名注入、不能按参数取 db/工厂，等于逼着自建脚手架；"
                    "新用例用模块级 test_* + fixture；确需 subTest/setUpClass 时"
                    "文件头加 ALLOW_TESTCASE + 理由"))
        hacks = _sys_path_hacks(tree)
        if hacks:
            findings.append(Finding(
                rel, hacks[0], "sys-path-hack",
                f"模块级改写 sys.path {len(hacks)} 处：pytest 已把仓库根注入 sys.path，"
                "手写 insert 说明 import 路径假设有问题，删掉它并修正 import 或用相对包导入"))

        # ── [TEST-QUALITY P1] setup 类 helper 吞异常 → 前置失败静默、用例假绿
        if not allow_swallow:
            for func, limit, kind in _setup_helpers(tree):
                hits = _swallow_except_handlers(func, limit)
                if not hits:
                    continue
                lineno, _quiet = hits[0]
                stage = "fixture 准备段" if kind == "fixture" else "setup 阶段"
                findings.append(Finding(
                    rel, lineno, "setup-swallow-except",
                    f"{func.name}() 有 {len(hits)} 处 except 静默吞掉"
                    f"（pass/仅日志/空返回，首个 L{lineno}）："
                    f"{stage}失败被吞后用例会假绿；收窄异常类型、非预期异常必须 raise，"
                    "确需容错时文件头加 ALLOW_SWALLOW_EXCEPT + 理由"))

        # ── [TEST-QUALITY P1] 异常断言过宽 → 真实缺陷被当作预期错误放行
        if not allow_broad:
            for lineno in _raises_broad(tree):
                findings.append(Finding(
                    rel, lineno, "raises-broad",
                    "pytest.raises(Exception) 未收窄异常类型：TypeError/AttributeError "
                    "也会被当作预期错误放行；改为具体异常类型，并加 match= 或断言错误码；"
                    "确需兜底时文件头加 ALLOW_BROAD_RAISES + 理由"))

        # ── [TEST-QUALITY P1] 直连开发库 → 数据漂移 / 并发污染
        if not allow_real_db and path.name != "conftest.py" and "/e2e/" not in rel.replace("\\", "/"):
            for lineno in _real_db_connects(tree):
                findings.append(Finding(
                    rel, lineno, "real-db-dependency",
                    "测试直连开发库 architecture.db：开发库数据漂移或并发写入会导致"
                    "假通过/顺序依赖；改用 db fixture 或 tmp_path 快照；确需只读时"
                    "文件头加 ALLOW_REAL_DB + 理由"))

        # ── [TEST-QUALITY P2] 期望状态码过宽 → 成功/失败都通过，用例失去判别力
        if not allow_wide:
            for lineno, where, codes in _wide_status_sites(tree):
                findings.append(Finding(
                    rel, lineno, "status-any",
                    f"{where} 接受 {codes}：成功与失败都算通过，用例只剩"
                    "「服务没崩」；按用例拆成单码或参数化；确需宽松时文件头加"
                    "ALLOW_WIDE_STATUS + 理由"))

        if strict and not has_marker and path.name != "conftest.py" and all_test_defs:
            findings.append(Finding(
                rel, 0, "missing-marker", "模块级无 pytestmark"))
        if strict and file_has_status and not file_has_error:
            findings.append(Finding(
                rel, 0, "no-error-path",
                "文件内只有 2xx 断言，未覆盖 4xx/异常路径（提示，不阻断）"))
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


def _finding_severity(finding):
    """单条 finding 的严重级（pattern 可按条目覆盖 severity，缺省取 CHECKS）。"""
    return finding.severity or CHECKS.get(finding.code, ("low", ""))[0]


def report(findings, file_count, test_count, max_detail, as_json):
    findings = sorted(
        findings,
        key=lambda f: (-SEVERITY_RANK.get(_finding_severity(f), 0),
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
            max((_finding_severity(f) for f in grouped[c]),
                key=lambda s: SEVERITY_RANK.get(s, 0)), 0), c)):
        severity, why = CHECKS.get(code, ("low", ""))
        items = grouped[code]
        levels = {_finding_severity(f) for f in items}
        severity = "/".join(sorted(levels, key=lambda s: -SEVERITY_RANK.get(s, 0)))
        print(f"\n[{severity}] {code}  {len(items)} 处 —— {why}")
        for finding in items[:max_detail]:
            loc = f"{finding.path}:{finding.line}" if finding.line else finding.path
            print(f"  {loc}  {finding.message}")
        if len(items) > max_detail:
            print(f"  ... 其余 {len(items) - max_detail} 处见 --json")

    counts = defaultdict(int)
    for finding in findings:
        counts[_finding_severity(finding)] += 1
    print("\n汇总: " + " ".join(
        f"{level}={counts.get(level, 0)}" for level in ("high", "medium", "low")))
    return findings


def _severity_of(finding):
    """检查项的严重级（接受 Finding 或 code 字符串；未登记按 low）。"""
    if isinstance(finding, Finding):
        return SEVERITY_RANK.get(_finding_severity(finding), 1)
    return SEVERITY_RANK.get(CHECKS.get(finding, ("low", ""))[0], 1)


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
    parser.add_argument("--changed", nargs="?", const="HEAD", default=None,
                        metavar="BASE",
                        help="只扫相对 BASE（默认 HEAD，即未提交改动）有变更的测试文件；"
                             "配合 --baseline 实现「改动文件内不得新增问题」，供 pre-commit 用")
    parser.add_argument("--files", nargs="+", default=None, metavar="PATH",
                        help="只扫指定测试文件（零容忍自检：须位于 meta/tests/ 且为 test_*.py；"
                             "不读 lint_baseline.json；供 check_test_neutral.py / pre-commit 复用）")
    parser.add_argument("--sqlite-patterns", action="store_true",
                        help="[P1-7] 非 SQLite 后端模式 lint：按 manifest excluded_patterns "
                             "检出 sqlite3 直连/PRAGMA/sqlite_master/AUTOINCREMENT/datetime('now') 等"
                             "（TEST_DB_BACKEND 为非 sqlite 时默认开启）")
    parser.add_argument("--sqlite-allow-baseline", default=None, metavar="PATH",
                        help="裸头 ALLOW_SQLITE_SYNTAX 存量命中基线 JSON"
                             "（默认 meta/tests/lint_sqlite_allow_baseline.json，存在时自动生效）")
    parser.add_argument("--write-sqlite-allow-baseline", default=None, metavar="PATH",
                        help="生成裸头命中基线 JSON 后退出（只降不升，抬高需 --allow-raise）")
    parser.add_argument("--allow-raise", action="store_true",
                        help="配合 --write-sqlite-allow-baseline：允许抬高裸头计数并输出 [RAISE]")
    parser.add_argument("--reason", default=None,
                        help="配合 --allow-raise 说明抬高原因")
    args = parser.parse_args(argv)

    root = (Path(args.root) if args.root else REPO_ROOT / "meta" / "tests").resolve()
    if not root.exists():
        print(f"扫描根目录不存在: {root}", file=sys.stderr)
        return 2

    if args.write_sqlite_allow_baseline:
        return _write_sqlite_allow_baseline(args, root)

    files = collect_files(root, args.include_conftest)
    if args.files is not None:
        tests_root = (REPO_ROOT / "meta" / "tests").resolve()
        selected = []
        for raw in args.files:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = (REPO_ROOT / raw) if (REPO_ROOT / raw).exists() else Path(raw)
            candidate = candidate.resolve()
            try:
                candidate.relative_to(tests_root)
            except ValueError:
                print(f"--files 路径必须位于 meta/tests/: {raw}", file=sys.stderr)
                return 2
            if not candidate.name.startswith("test_") or candidate.suffix != ".py":
                print(f"--files 只接受 test_*.py: {raw}", file=sys.stderr)
                return 2
            if not candidate.is_file():
                print(f"--files 路径不存在: {raw}", file=sys.stderr)
                return 2
            if candidate not in selected:
                selected.append(candidate)
        files = selected
        # 零容忍自检：--files 不叠加 ratchet 基线
        args.baseline = None
        print(f"[files] 指定 {len(files)} 个测试文件（零容忍自检）")
    elif args.changed is not None:
        changed = _git_changed_files(args.changed)
        if changed is None:
            print("[changed] 退回全量扫描（changing set 不可用）", file=sys.stderr)
        else:
            total = len(files)
            files = [p for p in files if p.resolve() in changed]
            print(f"[changed] 相对 {args.changed} 有改动：{len(files)}/{total} 个测试文件")
    from meta.core.backend_contracts import ENV_TEST_BACKEND
    env_backend = os.environ.get(ENV_TEST_BACKEND, "").strip().lower()
    sqlite_patterns = args.sqlite_patterns or env_backend not in ("", "sqlite")
    sqlite_allow_baseline = load_sqlite_allow_baseline(args.sqlite_allow_baseline)
    findings, file_count, test_count = scan(
        files, strict=args.strict, sqlite_patterns=sqlite_patterns,
        sqlite_allow_baseline=sqlite_allow_baseline)
    # quarantine 清单只在扫全量目录时校验（--root 探针目录不掺入真实清单）
    if (args.files is None and root == (REPO_ROOT / "meta" / "tests").resolve()
            and QUARANTINE_FILE.exists()):
        findings.extend(scan_quarantine(QUARANTINE_FILE))
    # 测试文件必须登记 PG 白名单 / SQLITE_ONLY_TESTS：
    # --changed 只校验新增文件；全量校验所有文件（CI push 兜底，存量未登记由 baseline 冻结）
    if root == (REPO_ROOT / "meta" / "tests").resolve():
        findings.extend(_unregistered_new_test_findings(files, args.changed))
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
        blocking = [f for f in findings if _severity_of(f) >= threshold]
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