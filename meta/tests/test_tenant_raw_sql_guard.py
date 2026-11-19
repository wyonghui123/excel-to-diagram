# -*- coding: utf-8 -*-
"""raw SQL 租户绕过基线（只减不增）

依据: docs/specs/spec-tenant-model-2026-11-17/tasks.md T0.3 / T2.4

本文件本身要枚举 INSERT/UPDATE/DELETE 关键字，故声明 ALLOW_RAW_SQL 自豁免
（见 conftest._is_raw_sql_allowed）。

三类口径（docstring 一律排除）：
  1. 字面量只读：字符串含 ``FROM <租户表>`` 且同串无 ``tenant_id``；
  2. 动态表名只读：字符串含 ``FROM {...}`` / ``FROM {0}``（f-string / format 插值
     表名）且同串无 ``tenant_id``；
  3. 写语句：字符串以 ``INSERT INTO`` / ``UPDATE`` / ``DELETE FROM`` 开头，目标为
     租户表且同串无 ``tenant_id``。

口径 1/3 均支持「运行期追加」：若字符串所在函数调用了租户 helper（名字含
tenant 且含 condition/scope/guard，如 ``tenant_condition`` / ``_tenant_condition``
/ ``apply_tenant_scope``），视为已治理 —— 这些 helper 在运行期把谓词拼进 SQL，
静态字符串里看不到。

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
# 2026-11-19 复测：批次 14（权限/组织/认证 users 写路径）后
# 字面量 310→275（多个 _scope/_tenant 封装统一改名为 *_tenant_scope/*_scoped_*，
# 整函数被识别为已治理，其内部只读 SQL 一并豁免），写语句 20→7。
# 批次 15（审计/备注/工程变更/合同取价）后：字面量 265，写语句 0
# （audit_retry_worker / change_event_archive 的全局维护写入登记 WRITE_ALLOWLIST）。
# 本基线仍保持「只减不增」。
BASELINE = 265
BASELINE_DYNAMIC = 1
BASELINE_WRITE = 0

# 允许的例外：(相对路径, 表名, 理由)。新增需在本文件写清理由。
ALLOWLIST = set()

# 写语句豁免：audit_hash_chain 维护的是**全局** hash 链（prev_hash 串起全部行），
# 按租户过滤会破坏链连续性，故 audit_logs 的链维护 UPDATE 不加 tenant 谓词。
# audit_retry_worker / change_event_archive 是后台 thread / cron 的**全局维护**写入：
# 无请求租户上下文（ambient 会落到默认租户 1），且按主键 id 精确定位跨租户行，
# 加 tenant 谓词会静默漏更新，故豁免。
WRITE_ALLOWLIST = {
    ("meta/services/audit_hash_chain.py", "audit_logs"),
    ("meta/services/audit_retry_worker.py", "audit_logs"),
    ("meta/services/change_event_archive.py", "audit_logs"),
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


def is_guard_name(name: str) -> bool:
    """租户 helper 命名识别：tenant+condition/scope/guard，或 *_scoped_* 封装。"""
    low = (name or "").lower()
    if "scoped" in low:
        return True
    return "tenant" in low and any(k in low for k in ("condition", "scope", "guard"))


def _is_table_arg(arg: ast.AST) -> bool:
    """识别「把表名交给封装」的实参：``_xxx_table()`` / 变量 table / spec['table']。"""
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
        # 统一封装模式：self._rows(sql, params, _header_table()) / self._one(..., table)
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"_rows", "_one", "_fetch", "_query"}):
            if any(_is_table_arg(arg) for arg in node.args):
                return True
    return False


def _guarded_ranges(tree: ast.AST):
    """返回已治理函数的行号区间列表。"""
    ranges = []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _function_uses_guard(fn):
                ranges.append((fn.lineno, getattr(fn, "end_lineno", fn.lineno)))
    return ranges


def _in_ranges(lineno: int, ranges) -> bool:
    return any(start <= lineno <= end for start, end in ranges)


def _iter_string_constants(node: ast.AST, doc_ids, guarded=()):
    """产出 (sql, lineno)；已治理函数内的常量跳过。"""
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if id(child) in doc_ids:
                continue
            if guarded and _in_ranges(child.lineno, guarded):
                continue
            yield child.value, child.lineno


def _literal_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    found = []
    for sql, _ in _iter_string_constants(tree, doc_ids, guarded):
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


def _dynamic_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    """动态表名：字符串含 FROM {...} 且未处于已治理函数内。"""
    found = []
    seen = set()
    for sql, lineno in _iter_string_constants(tree, doc_ids, guarded):
        if not _DYNAMIC_FROM_RE.search(sql) or "tenant_id" in sql.lower():
            continue
        snippet = " ".join(sql.strip().split())[:80]
        if snippet in seen:
            continue
        seen.add(snippet)
        found.append((rel, f"L{lineno}: {snippet}"))
    return found


def _write_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    found = []
    for sql, _ in _iter_string_constants(tree, doc_ids, guarded):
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
            guarded = _guarded_ranges(tree)
            literal.extend(_literal_violations(rel, tree, doc_ids, guarded))
            dynamic.extend(_dynamic_violations(rel, tree, doc_ids, guarded))
            write.extend(_write_violations(rel, tree, doc_ids, guarded))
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
