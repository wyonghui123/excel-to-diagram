# -*- coding: utf-8 -*-
"""raw SQL 租户绕过基线（只减不增）

依据: docs/specs/spec-tenant-model-2026-11-17/tasks.md T0.3 / T2.4

本文件本身要枚举 INSERT/UPDATE/DELETE 关键字，故声明 ALLOW_RAW_SQL 自豁免
（见 conftest._is_raw_sql_allowed）。

三类口径：
  1. 字面量只读：字符串常量含 ``FROM <租户表>`` 且同串无 ``tenant_id``；
  2. 动态表名只读：字符串含 ``FROM {...}`` / ``FROM {0}``（f-string / format
     插值表名）且同串无 ``tenant_id``，且所在函数未调用 ``tenant_condition`` /
     ``apply_tenant_scope``（docstring 除外）；
  3. 写语句：字符串以 ``INSERT INTO`` / ``UPDATE`` / ``DELETE FROM`` 开头，
     目标为租户表且同串无 ``tenant_id``。

每类各有 BASELINE（实施时实测值），后续只允许下降；新增绕过会直接失败。
"""
import ast
import re
from pathlib import Path

import pytest

from meta.core import tenancy

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = (PROJECT_ROOT / "meta" / "services", PROJECT_ROOT / "meta" / "api")

# 实测基线；只允许下降。
BASELINE = 431
BASELINE_DYNAMIC = 44
BASELINE_WRITE = 66

# 允许的例外：(相对路径, 表名, 理由)。新增需在本文件写清理由。
ALLOWLIST = set()

# 写语句豁免：audit_hash_chain 维护的是**全局** hash 链（prev_hash 串起全部行），
# 按租户过滤会破坏链连续性，故 audit_logs 的链维护 UPDATE 不加 tenant 谓词。
WRITE_ALLOWLIST = {
    ("meta/services/audit_hash_chain.py", "audit_logs"),
}

_FROM_RE = re.compile(r"\bFROM\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_DYNAMIC_FROM_RE = re.compile(r"\bFROM\s*[\{]", re.IGNORECASE)
_WRITE_RE = re.compile(
    r"^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)
_GUARD_NAMES = {"tenant_condition", "apply_tenant_scope"}


def _parse(path: Path):
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        # 模板文件（如 API_TEMPLATE.py）不是合法 Python，跳过
        return None


def _docstring_ids(tree: ast.AST):
    """收集模块/类/函数 docstring 常量的 id，避免把示例 SQL 当真实语句。"""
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


def _iter_string_constants(node: ast.AST, doc_ids):
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if id(child) in doc_ids:
                continue
            yield child.value


def _function_uses_guard(fn_node: ast.AST) -> bool:
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Name) and node.id in _GUARD_NAMES:
            return True
        if isinstance(node, ast.Attribute) and node.attr in _GUARD_NAMES:
            return True
    return False


def _literal_violations(rel: str, tree: ast.AST, doc_ids):
    found = []
    for sql in _iter_string_constants(tree, doc_ids):
        if "from" not in sql.lower():
            continue
        tables = {t.lower() for t in _FROM_RE.findall(sql)}
        hits = sorted(t for t in tables if tenancy.is_tenant_scoped(t))
        if not hits or "tenant_id" in sql.lower():
            continue
        for table in hits:
            if (rel, table) in ALLOWLIST:
                continue
            found.append((rel, table))
    return found


def _dynamic_violations(rel: str, tree: ast.AST, doc_ids):
    """动态表名：字符串含 FROM {...} 且所在函数内未使用租户 guard。"""
    found = []
    seen = set()

    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _function_uses_guard(fn):
            continue
        for sql in _iter_string_constants(fn, doc_ids):
            if not _DYNAMIC_FROM_RE.search(sql) or "tenant_id" in sql.lower():
                continue
            snippet = " ".join(sql.strip().split())[:80]
            if snippet in seen:
                continue
            seen.add(snippet)
            found.append((rel, f"{fn.name}(): {snippet}"))

    # 模块级（函数外）的动态表名 SQL：同一片段已在函数内报告则不重复计
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for sql in _iter_string_constants(node, doc_ids):
            if not _DYNAMIC_FROM_RE.search(sql) or "tenant_id" in sql.lower():
                continue
            snippet = " ".join(sql.strip().split())[:80]
            if snippet in seen:
                continue
            seen.add(snippet)
            found.append((rel, f"<module>: {snippet}"))
    return found


def _write_violations(rel: str, tree: ast.AST, doc_ids):
    found = []
    for sql in _iter_string_constants(tree, doc_ids):
        match = _WRITE_RE.match(sql)
        if not match:
            continue
        table = match.group(1).lower()
        if not tenancy.is_tenant_scoped(table):
            continue
        if "tenant_id" in sql.lower():
            continue
        if (rel, table) in WRITE_ALLOWLIST:
            continue
        found.append((rel, table))
    return found


def _collect():
    literal, dynamic, write = [], [], []
    for base in SCAN_DIRS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(PROJECT_ROOT).as_posix()
            tree = _parse(path)
            if tree is None:
                continue
            doc_ids = _docstring_ids(tree)
            literal.extend(_literal_violations(rel, tree, doc_ids))
            dynamic.extend(_dynamic_violations(rel, tree, doc_ids))
            write.extend(_write_violations(rel, tree, doc_ids))
    return literal, dynamic, write


def _fail(kind: str, found, baseline: int, hint: str):
    if len(found) > baseline:
        preview = "\n".join(f"  - {p}: {t}" for p, t in found[:10])
        pytest.fail(
            f"raw SQL 租户绕过（{kind}）{len(found)} 处 > 基线 {baseline}；"
            f"{hint}。示例:\n{preview}"
        )


def test_raw_sql_bypass_not_increased():
    literal, dynamic, write = _collect()
    _fail("字面量 FROM", literal, BASELINE,
          "新增查询须带 tenant_id 或走 tenant_sql_guard")
    _fail("动态表名", dynamic, BASELINE_DYNAMIC,
          "动态表名查询须在函数内调用 tenant_condition / apply_tenant_scope")
    _fail("写语句", write, BASELINE_WRITE,
          "写语句须带 tenant 谓词或登记 WRITE_ALLOWLIST")
