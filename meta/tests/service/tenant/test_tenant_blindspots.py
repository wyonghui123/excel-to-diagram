# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 静态护栏扫描正则需包含 sqlite3.connect / sqlite_master 字面量
"""租户静态盲区护栏（2026-12-15 P0）。

主护栏 `test_tenant_paths_all.py` 只识别字面量 `FROM <表>`、`FROM {..}`、写语句，
且按「函数内是否出现 guard」跳过；本文件补齐三条盲区棘轮：

  1. `%s` / `%(...)s` 动态表名 SQL（同串无 tenant_id、且不在已治理函数内）；
  2. `JOIN <租户表>` 未带租户谓词（同串无 tenant_id、且不在已治理函数内）；
  3. 业务层直连 `sqlite3.connect(` 的文件集合（不允许新增）。

基线只降不升：已有文件不可上升，新文件必须为 0。刷新只能通过
`TENANT_BLINDSPOT_UPDATE=1` 显式开启，且只允许下降。
"""

from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path

os.environ.setdefault("ALLOW_RAW_SQL", "1")

import pytest

pytestmark = pytest.mark.unit

from meta.core import tenancy

PROJECT_ROOT = Path(__file__).resolve().parents[4]
SCAN_DIRS = tuple(
    p for p in (PROJECT_ROOT / "meta" / name for name in (
        "api", "core", "database", "enums", "exports", "graphql", "handlers",
        "integrations", "messages", "meta", "seeds", "services", "tools",
    )) if p.is_dir()
)
BUSINESS_PREFIXES = ("meta/services/", "meta/api/")

BASELINE_PATH = Path(__file__).with_name("tenant_blindspot_baseline.json")
UPDATE_ENV = "TENANT_BLINDSPOT_UPDATE"

_SQL_RE = re.compile(r"\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b", re.IGNORECASE)
_PCT_TABLE_RE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|DELETE\s+FROM)\s+(?:%s|%\([^)]+\)s)\b", re.IGNORECASE)
_JOIN_RE = re.compile(r"\bJOIN\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_NATIVE_SQLITE_RE = re.compile(
    r"\bsqlite3\.connect\s*\(|\bfrom\s+sqlite3\s+import\s+[^\n]*\bconnect\b")
_PCT_PREFILTER = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|DELETE\s+FROM)\s+(?:%s|%\()", re.IGNORECASE)
_JOIN_PREFILTER = re.compile(
    r"\bJOIN\s+[A-Za-z_][A-Za-z0-9_]*\b", re.IGNORECASE)
_GUARD_NAMES = {"tenant_condition", "apply_tenant_scope"}
_SYSTEM_TABLES = {"sqlite_master", "sqlite_sequence", "sqlite_temp_master"}
COUNT_KEYS = ("pct_dynamic", "join_tenant")


def is_guard_name(name: str) -> bool:
    low = (name or "").lower()
    if "scoped" in low:
        return True
    if "tenant" not in low:
        return False
    keys = ("condition", "scope", "guard", "insert_parts", "values_parts",
            "tenant_exists")
    return any(k in low for k in keys)


def _docstring_ids(tree: ast.AST):
    ids = set()
    holders = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if not isinstance(node, holders):
            continue
        body = getattr(node, "body", [])
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            ids.add(id(body[0].value))
    return ids


def _is_table_arg(arg: ast.AST) -> bool:
    if isinstance(arg, ast.Call):
        callee = getattr(arg.func, "id", "") or getattr(arg.func, "attr", "")
        return callee.lower().endswith("_table")
    if isinstance(arg, ast.Name):
        low = arg.id.lower()
        return low == "table" or low.endswith("_table")
    if isinstance(arg, ast.Subscript):
        key = arg.slice
        return isinstance(key, ast.Constant) and key.value == "table"
    return False


def _function_uses_guard(fn_node: ast.AST) -> bool:
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Name) and (
                node.id in _GUARD_NAMES or is_guard_name(node.id)):
            return True
        if isinstance(node, ast.Attribute) and (
                node.attr in _GUARD_NAMES or is_guard_name(node.attr)):
            return True
        if isinstance(node, ast.Call):
            func_name = None
            if isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            elif isinstance(node.func, ast.Name):
                func_name = node.func.id
            if func_name in {"_rows", "_one", "_fetch", "_fetch_first",
                             "_query", "_execute"}:
                if any(_is_table_arg(arg) for arg in node.args):
                    return True
    return False


def _guarded_ranges(tree: ast.AST):
    ranges = []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _function_uses_guard(fn):
                ranges.append((fn.lineno, getattr(fn, "end_lineno", fn.lineno)))
    return ranges


def _in_ranges(lineno: int, ranges) -> bool:
    return any(start <= lineno <= end for start, end in ranges)


def _joined_str_text(node: ast.JoinedStr) -> str:
    parts = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            parts.append(value.value)
        elif isinstance(value, ast.FormattedValue):
            parts.append("{...}")
    return "".join(parts)


def _iter_string_constants(node: ast.AST, doc_ids, guarded):
    fragment_ids = set()
    for joined in (n for n in ast.walk(node) if isinstance(n, ast.JoinedStr)):
        for value in joined.values:
            if isinstance(value, ast.Constant):
                fragment_ids.add(id(value))
        if guarded and _in_ranges(joined.lineno, guarded):
            continue
        yield _joined_str_text(joined), joined.lineno
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if id(child) in doc_ids or id(child) in fragment_ids:
                continue
            if guarded and _in_ranges(child.lineno, guarded):
                continue
            yield child.value, child.lineno


def _scan_tree(tree: ast.AST):
    doc_ids = _docstring_ids(tree)
    guarded = _guarded_ranges(tree)
    pct, join = [], []
    pct_seen, join_seen = set(), set()
    for sql, lineno in _iter_string_constants(tree, doc_ids, guarded):
        if not _SQL_RE.search(sql):
            continue
        low = sql.lower()
        if "tenant_id" in low:
            continue
        if _PCT_TABLE_RE.search(sql):
            snippet = " ".join(sql.strip().split())[:90]
            key = (lineno, snippet)
            if key not in pct_seen:
                pct_seen.add(key)
                pct.append(f"L{lineno}: {snippet}")
        for table in _JOIN_RE.findall(sql):
            table = table.lower()
            if table in _SYSTEM_TABLES or not tenancy.is_tenant_scoped(table):
                continue
            key = (lineno, table)
            if key not in join_seen:
                join_seen.add(key)
                join.append(f"L{lineno}: JOIN {table}")
    return {"pct_dynamic": pct, "join_tenant": join}


def audit_source(rel: str, source: str):
    """供测试与主扫描复用：返回单文件 {pct_dynamic:[...], join_tenant:[...]}。"""
    tree = ast.parse(source, filename=rel)
    return _scan_tree(tree)


def collect_current():
    files = {}
    native = set()
    for base in SCAN_DIRS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(PROJECT_ROOT).as_posix()
            try:
                source = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if rel.startswith(BUSINESS_PREFIXES) and _NATIVE_SQLITE_RE.search(source):
                native.add(rel)
            if not (_PCT_PREFILTER.search(source) or _JOIN_PREFILTER.search(source)):
                continue  # 预过滤：无动态表名 / JOIN 形态不可能命中盲区口径
            try:
                tree = ast.parse(source, filename=str(path))
            except SyntaxError:
                continue
            found = _scan_tree(tree)
            counts = {key: len(found[key]) for key in COUNT_KEYS}
            if any(counts.values()):
                files[rel] = counts
    return {"files": files, "native_sqlite_files": sorted(native)}


def _load_baseline():
    if not BASELINE_PATH.exists():
        return None
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def _write_baseline(files: dict, native: list):
    payload = {
        "_note": (
            "租户静态盲区基线（只降不升）：%s 动态表名 / JOIN 租户表按文件计数，"
            "新文件必须为 0；native_sqlite_files 为允许直连 sqlite3.connect 的存量文件集合。"
            "刷新：TENANT_BLINDSPOT_UPDATE=1 跑本文件测试（只允许下降）。"
        ),
        "files": {rel: value for rel, value in sorted(files.items())
                  if any(value.values())},
        "native_sqlite_files": sorted(native),
    }
    BASELINE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _diff_problems(current: dict, baseline: dict):
    problems = []
    base_files = baseline.get("files", {})
    for rel, cur in sorted(current["files"].items()):
        old = base_files.get(rel)
        if old is None:
            problems.append(f"新文件出现盲区 SQL: {rel} {cur}")
            continue
        for key in COUNT_KEYS:
            if cur.get(key, 0) > old.get(key, 0):
                problems.append(
                    f"{rel} {key} 上升: {old.get(key, 0)} → {cur.get(key, 0)}")
    allowed_native = set(baseline.get("native_sqlite_files", []))
    new_native = sorted(set(current["native_sqlite_files"]) - allowed_native)
    for rel in new_native:
        problems.append(f"新增直连 sqlite3.connect 文件: {rel}")
    return problems


def test_blindspot_baseline_not_increased():
    if os.environ.get(UPDATE_ENV) == "1":
        pytest.skip(reason="基线刷新模式下跳过断言")
    baseline = _load_baseline()
    assert baseline is not None, (
        f"缺少盲区基线 {BASELINE_PATH.name}；先运行 "
        f"{UPDATE_ENV}=1 python d:\\filework\\test.py "
        "--file meta/tests/service/tenant/test_tenant_blindspots.py 生成")
    problems = _diff_problems(collect_current(), baseline)
    assert not problems, (
        "租户静态盲区新增/上升（%s 表名 / JOIN 租户表 / 直连 sqlite3）：\n"
        + "\n".join(problems[:20])
        + "\n新增 SQL 请改走 tenant_scoped_query/execute 或 tenant_condition/apply_tenant_scope；"
          "新服务禁止 sqlite3.connect 直连。"
    )


def test_blindspot_refresh_only_lowers():
    if os.environ.get(UPDATE_ENV) != "1":
        pytest.skip(reason=f"缺少前提：未设置 {UPDATE_ENV}=1，防误改棘轮基线")
    current = collect_current()
    baseline = _load_baseline()
    if baseline is None:
        _write_baseline(current["files"], current["native_sqlite_files"])
        return
    problems = _diff_problems(current, baseline)
    assert not problems, (
        "盲区基线刷新只允许下降，禁止把新增违规写入基线：\n"
        + "\n".join(problems[:20]))
    merged = {}
    base_files = baseline.get("files", {})
    for rel, cur in current["files"].items():
        old = base_files.get(rel, {})
        merged[rel] = {key: min(old.get(key, 0), cur.get(key, 0))
                       for key in COUNT_KEYS}
    native = sorted(set(baseline.get("native_sqlite_files", []))
                    & set(current["native_sqlite_files"]))
    _write_baseline(merged, native)


def test_scanner_detects_blindspot_sql():
    """扫描器自检：裸 %s 表名 / JOIN 租户表被识别，guard 封装内不误报。"""
    bare = audit_source("meta/services/demo.py", (
        "def f(self, table):\n"
        "    return self.ds.query('SELECT * FROM %s WHERE id = ?' % table, [1])\n"
        "def g(self):\n"
        "    return self.ds.query('SELECT o.id FROM sales_orders o '\n"
        "        'JOIN items i ON i.id = o.id WHERE o.id = ?', [1])\n"
        "def ok(self):\n"
        "    return tenant_scoped_query(self.ds, 'SELECT * FROM %s WHERE id = ?' % 'sales_orders', [1])\n"
    ))
    assert len(bare["pct_dynamic"]) == 1
    assert len(bare["join_tenant"]) == 1
    assert "JOIN sales_orders" not in " ".join(bare["join_tenant"])

    platform = audit_source("meta/services/demo.py", (
        "def h(self):\n"
        "    return self.ds.query('SELECT * FROM type_definitions WHERE id = ?', [1])\n"
        "def j(self):\n"
        "    return self.ds.query('SELECT t.id FROM sales_orders o '\n"
        "        'JOIN type_definitions t ON t.id = o.id WHERE o.tenant_id = 1', [1])\n"
    ))
    assert platform == {"pct_dynamic": [], "join_tenant": []}
