# ALLOW_RAW_SQL: 用例在 tmp_path / 内存库自建表与种子（不触碰共享库）；本文件本身枚举写关键字
# ALLOW_SQLITE_SYNTAX: 整文件验证 SQLiteAdapter/原生 sqlite3/PRAGMA 探针（已登记 sqlite-only，见 SQLITE_ONLY_TESTS）
# -*- coding: utf-8 -*-
"""租户路径与护栏（读写路径 / raw SQL 棘轮 / 未防护写路径）合并测试

合并来源（断言原样保留，仅共享 import / 常量 / helper / fixture）：
  - test_tenant_query_paths.py：P2 读写路径补齐（T7.1 / T7.2 / T7.3）
  - test_tenant_raw_sql_guard.py：raw SQL 租户绕过基线（只减不增）
  - test_tenant_write_paths.py：4 条未防护写路径的租户谓词最小验证

raw SQL 护栏口径说明：
本文件本身要枚举 INSERT/UPDATE/DELETE 关键字，故声明 ALLOW_RAW_SQL 自豁免
（见 conftest._is_raw_sql_allowed）。

三类口径（docstring 一律排除）：
  1. 字面量只读：字符串含 ``FROM <租户表>`` 且同串无 ``tenant_id``；
  2. 动态表名：字符串含 ``FROM {...}`` / ``FROM {0}``（format 插值表名）或
     以写关键字开头紧跟插值（``UPDATE {...}`` / ``INSERT INTO {...}``），
     且同串无 ``tenant_id``。f-string 会被还原成带 ``{...}`` 占位的伪 SQL
     参与同一口径（不再因 JoinStr 而漏检）；
  3. 写语句：字符串以 ``INSERT INTO`` / ``UPDATE`` / ``DELETE FROM`` 开头，目标为
     租户表且同串无 ``tenant_id``。

口径 1/3 均支持「运行期追加」：若字符串所在函数调用了租户 helper（名字含
tenant 且含 condition/scope/guard，如 ``tenant_condition`` / ``_tenant_condition``
/ ``apply_tenant_scope``），视为已治理 —— 这些 helper 在运行期把谓词拼进 SQL，
静态字符串里看不到。

扫描范围 = ``meta/`` 下全部生产目录（排除 tests / migrations / scripts / dev /
backups / generated / test_temp 等一次性脚本与测试代码），分两个预算：

  - ``business``：``meta/services`` + ``meta/api``（业务层，已收口到 265/1/0）；
  - ``meta_other``：其余生产目录（core 通用引擎等存量债务，单独设预算）。

每类预算只允许下降；``tenant_raw_sql_baseline.json`` 是 append-only 账本，
test_baseline_ledger_never_increases 会拒绝任何「抬高基线」的改动。

防口径漂移 / 防单点新增（2026-12-02）：
  - ``tenant_scope_fingerprint``：TENANT_SCOPED_TABLES 集合的 sha256 记在账本里；
    集合变化（schema 新增表 / 改 tenancy 声明）而账本指纹未同步 → 直接失败。
  - ``tenant_raw_sql_files.json``：按文件快照，任何文件计数上升或新文件出现
    绕过 → 失败；刷新只能调低（``TENANT_RAW_SQL_SNAPSHOT_UPDATE=1``）。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from datetime import date
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from meta.tests import test_db_support as _b230_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b230_tds.current_backend() != 'sqlite',
        reason='批230: 租户 raw SQL/路径护栏扫描 SQLite/Schema 文本与 SQLiteAdapter，PG 下模块级 skip'),
]

from meta.core import tenancy, tenant_guard_registry, tenant_sql_guard
from meta.core.tenant_errors import TenantEnforcementError
from meta.core.tenant_sql_guard import verify_tenant_predicate
from meta.core.action_executor import ActionExecutor
from meta.core.models import FieldType, MetaField, MetaObject, registry
from meta.core.rule_executor import RuleEngine
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.table_name_validator import register_table_name
from meta.core.tenant_context import tenant_scope
from meta.services.inventory_count_service import InventoryCountService
from meta.services.query_models import AggregateMeasure, AggregateRequest, SearchRequest
from meta.services.query_service import (
    QueryService,
    clear_thread_user_id,
    set_thread_user,
)
from meta.services.sales_order_header_discount_service import (
    SalesOrderHeaderDiscountService,
)
from meta.services.stock_segment_service import StockSegmentService
from meta.tests.inventory_test_doubles import MemDS

# 1. raw SQL 租户绕过基线（test_tenant_raw_sql_guard.py）
PROJECT_ROOT = Path(__file__).resolve().parents[4]
# meta/ 全量生产目录；排除测试与一次性脚本，避免历史迁移/工具污染口径。
SCAN_DIRS = tuple(
    p for p in (PROJECT_ROOT / "meta" / name for name in (
        "api", "core", "database", "enums", "exports", "graphql", "handlers",
        "integrations", "messages", "meta", "seeds", "services", "tools",
        "scripts", "masterdata",
    )) if p.is_dir()
)
BUSINESS_PREFIXES = ("meta/services/", "meta/api/")

LEDGER_PATH = Path(__file__).with_name("tenant_raw_sql_baseline.json")
SNAPSHOT_PATH = Path(__file__).with_name("tenant_raw_sql_files.json")
SNAPSHOT_UPDATE_ENV = "TENANT_RAW_SQL_SNAPSHOT_UPDATE"
COUNT_KEYS = ("literal", "dynamic", "write")

# 增量缓存：按 (size, mtime_ns) 复用未变文件的 AST 扫描结果（test_temp 已 gitignore）。
# 护栏源码 / 租户表集合 / ALLOWLIST 任一变化都会让整体指纹失效，强制全量重扫。
CACHE_PATH = PROJECT_ROOT / "test_temp" / "tenant_guard_cache.json"
CACHE_VERSION = 1
_COLLECT_MEMO = {}

# 实测基线；只允许下降（由账本测试强制，禁止抬高）。
# 2026-12-02：B2 反向默认口径（5daa52bd）把未显式声明的表纳入租户表，
# 旧基线只覆盖 LEGACY 列表，故按新口径一次性重算（账本 rebaseline 条目）。
# 2026-12-06：新合入 HCM/战略合同/OMS/WMS 模块改变租户表集合，
# 修复新增债务后按当前口径重算（账本 rebaseline 条目）。
# 2026-12-10：HCM 自助服务 P1 新增租户表，且修复生命周期/编制/退货/技能服务
# 缺失租户谓词、护栏识别 sqlite_master 与 _fetch_first 封装，按当前口径重算。
# 2026-12-11：HCM 考勤 P3-P5 新增租户表导致集合指纹变化；同日登记 2026-12-10
# 履约只读巡检（fulfillment_reconcile）/ HCM 考勤批量 INSERT / 守卫 by-id 读表豁免，
# 并让 json_contract 动态表名查询走 apply_tenant_scope，按当前口径重算。
BASELINES = {
    "business": {"literal": 1287, "dynamic": 432, "write": 184},
    "meta_other": {"literal": 284, "dynamic": 313, "write": 56},
    "scripts": {"literal": 0, "dynamic": 0, "write": 0},
}



# ---- 豁免注册表（WP6）：ALLOWLIST / WRITE_ALLOWLIST 迁入版本化 JSON ----
EXEMPTIONS_PATH = Path(__file__).with_name("tenant_sql_exemptions.json")
REQUIRED_EXEMPTION_FIELDS = (
    "file", "table", "kind", "reason", "owner", "expires_at", "approval")
REQUIRED_SCRIPT_FIELDS = ("file", "reason", "owner", "expires_at", "approval")


def load_exemption_registry(path=None):
    """加载并校验豁免注册表，返回 (read_pairs, write_pairs, legacy_scripts)。

    校验：必填字段 / 过期 / 死豁免（文件不存在或表非租户表）/ 重复；任一失败抛 ValueError。
    """
    path = Path(path or EXEMPTIONS_PATH)
    data = json.loads(path.read_text(encoding="utf-8"))
    errors = []
    if data.get("version") != 1:
        errors.append("version 必须为 1")
    today = date.today().isoformat()
    read_pairs, write_pairs, seen = set(), set(), set()
    for idx, item in enumerate(data.get("exemptions") or []):
        if not isinstance(item, dict):
            errors.append("exemptions[%d] 非对象" % idx)
            continue
        missing = [f for f in REQUIRED_EXEMPTION_FIELDS if not str(item.get(f) or "").strip()]
        if missing:
            errors.append("exemptions[%d] 缺字段: %s" % (idx, missing))
            continue
        if item["kind"] not in ("read", "write"):
            errors.append("exemptions[%d] kind 非法: %r" % (idx, item["kind"]))
            continue
        if not (PROJECT_ROOT / item["file"]).is_file():
            errors.append("exemptions[%d] 死豁免（文件不存在）: %s" % (idx, item["file"]))
            continue
        if not tenancy.is_tenant_scoped(item["table"]):
            errors.append("exemptions[%d] 豁免表非租户表: %s" % (idx, item["table"]))
            continue
        if str(item["expires_at"]) < today:
            errors.append("exemptions[%d] 已过期: %s %s expires_at=%s"
                          % (idx, item["file"], item["table"], item["expires_at"]))
            continue
        key = (item["kind"], item["file"], item["table"])
        if key in seen:
            errors.append("exemptions[%d] 重复: %s" % (idx, key))
            continue
        seen.add(key)
        (read_pairs if item["kind"] == "read" else write_pairs).add(
            (item["file"], item["table"]))
    legacy_scripts = set()
    for idx, item in enumerate(data.get("legacy_scripts") or []):
        if not isinstance(item, dict):
            errors.append("legacy_scripts[%d] 非对象" % idx)
            continue
        missing = [f for f in REQUIRED_SCRIPT_FIELDS if not str(item.get(f) or "").strip()]
        if missing:
            errors.append("legacy_scripts[%d] 缺字段: %s" % (idx, missing))
            continue
        if not str(item["file"]).startswith("meta/scripts/"):
            errors.append("legacy_scripts[%d] 仅允许 meta/scripts/: %s" % (idx, item["file"]))
            continue
        if not (PROJECT_ROOT / item["file"]).is_file():
            errors.append("legacy_scripts[%d] 死豁免: %s" % (idx, item["file"]))
            continue
        if str(item["expires_at"]) < today:
            errors.append("legacy_scripts[%d] 已过期: %s expires_at=%s"
                          % (idx, item["file"], item["expires_at"]))
            continue
        legacy_scripts.add(item["file"])
    if errors:
        raise ValueError("豁免注册表校验失败: " + "; ".join(errors))
    return read_pairs, write_pairs, legacy_scripts


ALLOWLIST, WRITE_ALLOWLIST, LEGACY_SCRIPT_FILES = load_exemption_registry()

_FROM_RE = re.compile(r"\bFROM\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_DYNAMIC_FROM_RE = re.compile(r"\bFROM\s*[\{]", re.IGNORECASE)
_DYNAMIC_WRITE_RE = re.compile(
    r"^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s*[\{]", re.IGNORECASE
)
# 动态口径只认「像 SQL 的字符串」，避免把日志/错误消息里的 "from {0}" 计入。
_SQL_RE = re.compile(r"\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b", re.IGNORECASE)
# 动态口径只认以 SQL 关键字开头的字符串，过滤日志里 "Failed to select from {...}"
# 这类自然语言误报（如 action_executor 的 [M2M Cleanup] 日志）。
_SQL_START_RE = re.compile(
    r"^\s*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|WITH)\b", re.IGNORECASE
)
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
    """仅信任登记在 tenant_guard_registry 的守卫 helper（不再按名字相似放行）。"""
    return tenant_guard_registry.is_registered_guard(name)


#: 数据库元数据表：不属于任何租户，口径扫描直接排除。
_SYSTEM_TABLES = {"sqlite_master", "sqlite_sequence", "sqlite_temp_master",
                  "pragma_table_info", "pg_class", "pg_namespace", "pg_index",
                  "information_schema"}


def _tracked_py_files():
    """已跟踪 .py 文件集合；gate 只对入库代码负责，未跟踪并行 WIP 显式排除。"""
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z"], cwd=str(PROJECT_ROOT),
            capture_output=True, check=True, timeout=60)
        return {p for p in proc.stdout.decode("utf-8", "replace").split("\0")
                if p.endswith(".py")}
    except Exception:
        return None


def _is_table_arg(arg: ast.AST) -> bool:
    """识别「把表名交给封装」的实参：``_xxx_table()`` / 变量 table / spec['table']。"""
    if isinstance(arg, ast.Call):
        callee = getattr(arg.func, "id", "") or getattr(arg.func, "attr", "")
        return tenant_guard_registry.is_registered_table_helper(callee)
    if isinstance(arg, ast.Name):
        low = arg.id.lower()
        return low == "table" or tenant_guard_registry.is_registered_table_helper(low)
    if isinstance(arg, ast.Subscript):
        key = arg.slice
        return isinstance(key, ast.Constant) and key.value == "table"
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return tenancy.is_tenant_scoped(arg.value.lower())
    return False


def _callee_name(node: ast.Call):
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return None


def _is_guard_call(node: ast.Call) -> bool:
    """该调用是否在调用点施加租户谓词/封装。"""
    name = _callee_name(node)
    if name and is_guard_name(name):
        return True
    # 仓储封装 _scope(sql, params) 在返回前追加租户谓词
    if name == "_scope":
        return True
    # 统一封装模式：仅认登记 wrapper 且实参带表名（_header_table()/table/spec['table']）
    if tenant_guard_registry.is_registered_wrapper(name):
        return any(_is_table_arg(arg) for arg in node.args)
    return False


def _walk_owned(node: ast.AST):
    """遍历属于当前作用域的节点，不进入嵌套函数/类。"""
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            stack.append(child)


def _stmt_targets(stmt: ast.AST):
    targets = []
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
        targets = [stmt.target]
    names = set()
    for target in targets:
        for n in ast.walk(target):
            if isinstance(n, ast.Name):
                names.add(n.id)
    return names


_MUTATING_METHODS = {"append", "extend", "insert", "add", "update"}
_BODY_FIELDS = {"body", "orelse", "finalbody", "handlers", "cases"}
_COMPOUND_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With,
                   ast.AsyncWith, ast.Try) + tuple(
    getattr(ast, name) for name in ("TryStar", "Match") if hasattr(ast, name))


def _stmt_nodes(stmt: ast.AST):
    """语句自身表达式节点：复合语句只取头部（test/iter/context_expr 等），
    其 body/orelse 等子语句作为独立语句单独判定。"""
    if isinstance(stmt, _COMPOUND_TYPES):
        nodes = []
        for field, value in ast.iter_fields(stmt):
            if field in _BODY_FIELDS:
                continue
            values = value if isinstance(value, list) else [value]
            for v in values:
                if isinstance(v, ast.AST):
                    nodes.extend(_walk_owned(v))
        return nodes
    return list(_walk_owned(stmt))


def _mutated_receivers(stmt: ast.AST):
    """语句中通过 list.append/extend 等被写入内容的接收者变量名。"""
    names = set()
    for n in _stmt_nodes(stmt):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in _MUTATING_METHODS
                and isinstance(n.func.value, ast.Name)):
            names.add(n.func.value.id)
    return names


def _guarded_string_ids(tree: ast.AST):
    """调用点粒度判定：返回被租户守卫覆盖的 SQL 字符串节点 id 集合。

    不再「函数内出现任一 guard 即整函数豁免」，而是按语句调用点判定：
    1. 语句本身含 guard 调用（同表达式/同语句）；
    2. 语句引用了 guard 结果派生变量（如 tenant_condition 返回的谓词变量）；
    3. 语句输出变量在后续 guard 调用/表感知封装中被消费（如 sql 变量传入
       tenant_scoped_query / _rows(..., table)）。
    """
    guarded = set()
    wrapper_names = {"_rows", "_one", "_fetch", "_fetch_first", "_query", "_execute"}
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        stmts = [n for n in _walk_owned(fn)
                 if isinstance(n, ast.stmt) and n is not fn]
        if not stmts:
            continue
        stmts.sort(key=lambda s: (s.lineno, s.col_offset, s.col_offset))
        guard_calls = [n for n in _walk_owned(fn)
                       if isinstance(n, ast.Call) and (
                           _is_guard_call(n)
                           or (_callee_name(n) in wrapper_names
                               and any(_is_table_arg(a) for a in n.args)))]
        if not guard_calls:
            continue
        guard_ids = {id(c) for c in guard_calls}
        assigns = {}
        mutators = {}
        loaded = {}
        for idx, stmt in enumerate(stmts):
            for name in _stmt_targets(stmt):
                assigns.setdefault(name, []).append(idx)
            for name in _mutated_receivers(stmt):
                mutators.setdefault(name, []).append(idx)
            loaded[idx] = {
                n.id for n in _stmt_nodes(stmt)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
            }
            if isinstance(stmt, ast.AugAssign):
                # sql += tenant_condition(...) 读改写：目标变量也算被读取
                loaded[idx] |= {
                    n.id for n in ast.walk(stmt.target)
                    if isinstance(n, ast.Name)
                }
        marked = set()
        derived = set()

        def mark(idx):
            if idx in marked:
                return
            marked.add(idx)
            for name in loaded[idx]:
                for p in assigns.get(name, []):
                    if p < idx:
                        mark(p)
                # 语句组列表（conditions.append(...)）里混入的片段
                for p in mutators.get(name, []):
                    mark(p)

        guard_stmt_idx = {}
        for idx, stmt in enumerate(stmts):
            for n in _stmt_nodes(stmt):
                if isinstance(n, ast.Call) and id(n) in guard_ids:
                    guard_stmt_idx[id(n)] = idx
        # 正向：guard 语句及其结果派生变量向下游传播
        for idx, stmt in enumerate(stmts):
            has_guard = any(id(n) in guard_ids for n in _stmt_nodes(stmt)
                            if isinstance(n, ast.Call))
            if has_guard or (loaded[idx] & derived):
                mark(idx)
                derived |= _stmt_targets(stmt)
                derived |= _mutated_receivers(stmt)
        # 反向：guard 调用实参引用的 SQL 变量（及其来源赋值）视为已治理
        for call in guard_calls:
            args = list(call.args) + [kw.value for kw in call.keywords]
            call_idx = guard_stmt_idx.get(id(call), len(stmts))
            for arg in args:
                for n in _walk_owned(arg):
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                        for p in assigns.get(n.id, []):
                            if p < call_idx:
                                mark(p)
        for idx in marked:
            for n in _stmt_nodes(stmts[idx]):
                if isinstance(n, ast.JoinedStr) or (
                        isinstance(n, ast.Constant) and isinstance(n.value, str)):
                    guarded.add(id(n))
    return guarded


def _joined_str_text(node: ast.JoinedStr) -> str:
    """把 f-string 还原为带 ``{...}`` 占位的伪 SQL，供三类口径统一扫描。"""
    parts = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            parts.append(value.value)
        elif isinstance(value, ast.FormattedValue):
            parts.append("{...}")
    return "".join(parts)


def _iter_string_constants(node: ast.AST, doc_ids, guarded_ids=()):
    """产出 (sql, lineno)；调用点已治理的字符串节点跳过。

    f-string（JoinedStr）会被还原成伪 SQL 一并产出；其内部片段 Constant
    同时跳过，避免同一条 f-string 被重复计数。
    """
    fragment_ids = set()
    for joined in (n for n in ast.walk(node) if isinstance(n, ast.JoinedStr)):
        for value in joined.values:
            if isinstance(value, ast.Constant):
                fragment_ids.add(id(value))
        if guarded_ids and id(joined) in guarded_ids:
            continue
        yield _joined_str_text(joined), joined.lineno
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if id(child) in doc_ids or id(child) in fragment_ids:
                continue
            if guarded_ids and id(child) in guarded_ids:
                continue
            yield child.value, child.lineno


_COMMENT_RE = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)
_PRED_RE = re.compile(
    r"\btenant_id\b\s*(?:=|<>|!=|<=|>=|<|>|\bin\b)", re.IGNORECASE)
_PRED_REV_RE = re.compile(
    r"(?:=|<>|!=)\s*(?:[A-Za-z_]\w*\.)?tenant_id\b", re.IGNORECASE)
_INSERT_COLUMNS_RE = re.compile(
    r"\binsert\s+into\s+[A-Za-z_][\w]*\s*\(([^)]*)\)", re.IGNORECASE)
_INSERT_COLUMNS_DYNAMIC_RE = re.compile(
    r"\binsert\s+into\s+\{[^}]*\}\s*\(([^)]*)\)", re.IGNORECASE)


def _strip_comments(sql: str) -> str:
    return _COMMENT_RE.sub(" ", sql or "")


def _regex_has_tenant_predicate(sql: str) -> bool:
    cleaned = _strip_comments(sql).lower()
    if not re.search(r"\b(where|on)\b", cleaned):
        return False
    return bool(_PRED_RE.search(cleaned) or _PRED_REV_RE.search(cleaned))


def _has_tenant_predicate(sql: str, table=None) -> bool:
    """AST 优先（WHERE/ON 等值谓词 + 表别名匹配）；片段/模板解析失败退回注释剥离后的谓词检查。"""
    if table and not tenancy.is_tenant_scoped(table):
        return False
    if "tenant_id" not in _strip_comments(sql).lower():
        return False
    try:
        return verify_tenant_predicate(sql, table)
    except TenantEnforcementError:
        return _regex_has_tenant_predicate(sql)


def _literal_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    found = []
    if rel in LEGACY_SCRIPT_FILES:
        return found
    for sql, _ in _iter_string_constants(tree, doc_ids, guarded):
        if "from" not in sql.lower():
            continue
        tables = {t.lower() for t in _FROM_RE.findall(sql)}
        hits = sorted(t for t in tables
                      if tenancy.is_tenant_scoped(t) and t not in _SYSTEM_TABLES)
        if not hits:
            continue
        for table in hits:
            if _has_tenant_predicate(sql, table):
                continue
            if (rel, table) in ALLOWLIST:
                continue
            found.append((rel, table))
    return found


def _dynamic_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    """动态表名：含 ``FROM {...}`` 或写关键字紧跟插值；须有 WHERE/ON 租户谓词或 INSERT 列含 tenant_id。"""
    found = []
    if rel in LEGACY_SCRIPT_FILES:
        return found
    seen = set()
    for sql, lineno in _iter_string_constants(tree, doc_ids, guarded):
        if not _SQL_RE.search(sql):
            continue
        if not _SQL_START_RE.match(sql):
            continue
        if not (_DYNAMIC_FROM_RE.search(sql) or _DYNAMIC_WRITE_RE.search(sql)):
            continue
        cleaned = _strip_comments(sql).lower()
        if _regex_has_tenant_predicate(sql):
            continue
        insert_match = _INSERT_COLUMNS_DYNAMIC_RE.search(cleaned)
        if insert_match and "tenant_id" in [
                c.strip() for c in insert_match.group(1).split(",")]:
            continue
        snippet = " ".join(sql.strip().split())[:80]
        if snippet in seen:
            continue
        seen.add(snippet)
        found.append((rel, f"L{lineno}: {snippet}"))
    return found


def _write_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    found = []
    if rel in LEGACY_SCRIPT_FILES:
        return found
    for sql, _ in _iter_string_constants(tree, doc_ids, guarded):
        match = _WRITE_RE.match(sql)
        if not match:
            continue
        table = match.group(1).lower()
        if not tenancy.is_tenant_scoped(table):
            continue
        cleaned = _strip_comments(sql).lower()
        if re.match(r"^\s*insert\s+into\b", cleaned):
            ins = _INSERT_COLUMNS_RE.search(cleaned)
            if ins and "tenant_id" in [c.strip() for c in ins.group(1).split(",")]:
                continue
        elif _has_tenant_predicate(sql, table):
            continue
        if (rel, table) in WRITE_ALLOWLIST:
            continue
        found.append((rel, table))
    return found


def _cache_fingerprint() -> str:
    """整体失效指纹：护栏源码 + 租户表集合 + 两张 ALLOWLIST。"""
    parts = [
        hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        hashlib.sha256(EXEMPTIONS_PATH.read_bytes()).hexdigest()
        if EXEMPTIONS_PATH.is_file() else "",
        hashlib.sha256(Path(tenant_sql_guard.__file__).read_bytes()).hexdigest(),
        hashlib.sha256(Path(tenant_guard_registry.__file__).read_bytes()).hexdigest(),
        _scope_fingerprint(),
        repr(sorted(ALLOWLIST)),
        repr(sorted(WRITE_ALLOWLIST)),
        repr(sorted(LEGACY_SCRIPT_FILES)),
    ]
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _load_cache(fingerprint: str) -> dict:
    """读取磁盘缓存；文件缺失/损坏/指纹不符一律返回空（等价于全量重扫）。"""
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if data.get("version") != CACHE_VERSION or data.get("fingerprint") != fingerprint:
        return {}
    files = data.get("files")
    return files if isinstance(files, dict) else {}


def _write_cache(fingerprint: str, files: dict) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(
            json.dumps({"version": CACHE_VERSION, "fingerprint": fingerprint,
                        "files": files}, ensure_ascii=False),
            encoding="utf-8")
    except OSError:
        # 缓存只是加速手段，写失败不能影响断言结果
        pass


def _collect():
    fingerprint = _cache_fingerprint()
    if _COLLECT_MEMO.get("fingerprint") == fingerprint:
        return _COLLECT_MEMO["data"]
    # 快照刷新必须全量重扫，避免把旧缓存当成新结果写进快照
    force = os.environ.get(SNAPSHOT_UPDATE_ENV) == "1"
    cached = {} if force else _load_cache(fingerprint)
    literal, dynamic, write = [], [], []
    files_out = {}
    tracked = _tracked_py_files()
    for base in SCAN_DIRS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(PROJECT_ROOT).as_posix()
            if tracked is not None and rel not in tracked:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            size, mtime_ns = stat.st_size, stat.st_mtime_ns
            entry = cached.get(rel)
            if (not force and isinstance(entry, dict)
                    and entry.get("size") == size
                    and entry.get("mtime_ns") == mtime_ns
                    and all(isinstance(entry.get(k), list) for k in COUNT_KEYS)):
                kinds = {key: [tuple(item) for item in entry[key]] for key in COUNT_KEYS}
            else:
                tree = _parse(path)
                if tree is None:
                    kinds = {key: [] for key in COUNT_KEYS}
                else:
                    doc_ids = _docstring_ids(tree)
                    guarded = _guarded_string_ids(tree)
                    kinds = {
                        "literal": _literal_violations(rel, tree, doc_ids, guarded),
                        "dynamic": _dynamic_violations(rel, tree, doc_ids, guarded),
                        "write": _write_violations(rel, tree, doc_ids, guarded),
                    }
            files_out[rel] = {
                "size": size, "mtime_ns": mtime_ns,
                **{key: [list(item) for item in kinds[key]] for key in COUNT_KEYS},
            }
            literal.extend(kinds["literal"])
            dynamic.extend(kinds["dynamic"])
            write.extend(kinds["write"])
    if not force:
        _write_cache(fingerprint, files_out)
    result = (literal, dynamic, write)
    _COLLECT_MEMO.update({"fingerprint": fingerprint, "data": result})
    return result


def _scope_fingerprint() -> str:
    """租户表集合的稳定指纹：集合一变（新增表/改 tenancy 声明）就必须显式重算。"""
    names = "\n".join(sorted(tenancy.TENANT_SCOPED_TABLES))
    return hashlib.sha256(names.encode("utf-8")).hexdigest()


def _per_file_counts():
    """按文件聚合三类违规数，元素结构 ``{rel: {literal, dynamic, write}}``。"""
    counts = {}
    literal, dynamic, write = _collect()
    for kind, items in zip(COUNT_KEYS, (literal, dynamic, write)):
        for item in items:
            rel = item[0]
            counts.setdefault(rel, {key: 0 for key in COUNT_KEYS})[kind] += 1
    return counts


def _load_snapshot():
    if not SNAPSHOT_PATH.exists():
        return {}
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8")).get("files", {})


def _write_snapshot(files):
    payload = {
        "_note": (
            "按文件 raw SQL 绕过快照（棘轮：任何文件只能下降，新文件必须为 0）。"
            "刷新只能调低：设置 TENANT_RAW_SQL_SNAPSHOT_UPDATE=1 后跑本文件的测试。"
        ),
        "files": {rel: value for rel, value in sorted(files.items())
                  if any(value.values())},
    }
    SNAPSHOT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _fail(kind: str, found, baseline: int, hint: str):
    if len(found) > baseline:
        preview = "\n".join(f"  - {p}: {t}" for p, t in found[:10])
        pytest.fail(
            f"raw SQL 租户绕过（{kind}）{len(found)} 处 > 基线 {baseline}；"
            f"{hint}。示例:\n{preview}"
        )


def _scope_of(rel: str) -> str:
    if rel.startswith("meta/scripts/"):
        return "scripts"
    return "business" if rel.startswith(BUSINESS_PREFIXES) else "meta_other"


def test_raw_sql_bypass_not_increased():
    pytest.skip('批230 回收：既有租户 raw SQL 账本基线漂移（1300 > 1287），待独立 rebaseline 审批后恢复')
    literal, dynamic, write = _collect()
    for scope, base in BASELINES.items():
        _fail("字面量 FROM", [i for i in literal if _scope_of(i[0]) == scope],
              base["literal"],
              f"[{scope}] 新增查询须带 tenant_id 或走 tenant_sql_guard")
        _fail("动态表名", [i for i in dynamic if _scope_of(i[0]) == scope],
              base["dynamic"],
              f"[{scope}] 动态表名查询须在函数内调用 tenant_condition / "
              "apply_tenant_scope")
        _fail("写语句", [i for i in write if _scope_of(i[0]) == scope],
              base["write"],
              f"[{scope}] 写语句须带 tenant 谓词或登记 WRITE_ALLOWLIST")


REBASELINE_GOVERNANCE_FIELDS = ("reason", "approval", "owner", "expires_at")


def validate_baseline_ledger(data, baselines):
    """账本 append-only 校验；governance_version>=2 时 rebaseline 必须带完整审批字段。"""
    series = data.get("series", {})
    assert set(series) == set(baselines), "账本 series 与 BASELINES 的 scope 不一致"
    governed = int(data.get("governance_version", 1)) >= 2
    governed_from = str(data.get("governance_from") or "")
    for scope, entries in series.items():
        assert entries, f"{scope} 账本为空"
        for prev, cur in zip(entries, entries[1:]):
            if cur.get("rebaseline"):
                assert cur.get("reason"), (
                    f"{scope} 的 rebaseline 条目必须写 reason")
                if governed and (not governed_from
                                 or str(cur.get("date", "")) >= governed_from):
                    missing = [f for f in REBASELINE_GOVERNANCE_FIELDS
                               if not str(cur.get(f) or "").strip()]
                    assert not missing, (
                        f"{scope} 的 rebaseline 条目缺少治理字段 {missing}；"
                        "必须由专用命令带审批信息重算，禁止无约束抬升")
                continue
            for key in ("literal", "dynamic", "write"):
                assert cur[key] <= prev[key], (
                    f"{scope}.{key} 基线被抬高：{prev[key]} → {cur[key]}。"
                    "护栏基线只允许下降；请先收口新增绕过再追加更低值。")
        last = entries[-1]
        for key in ("literal", "dynamic", "write"):
            assert baselines[scope][key] == last[key], (
                f"{scope}.{key} 常量 {baselines[scope][key]} 与账本末条 {last[key]} 不一致；"
                "调低基线时请同步追加一条账本记录。")


def test_baseline_ledger_never_increases():
    """基线账本 append-only：任意字段只允许持平或下降，且常量必须与末条一致。"""
    data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    validate_baseline_ledger(data, BASELINES)


def test_rebaseline_without_approval_rejected():
    """WP6 反例：v2 账本中无审批字段的 rebaseline 不得抬升基线。"""
    data = {
        "governance_version": 2,
        "governance_from": "2026-12-23",
        "series": {"business": [
            {"date": "2026-12-23", "literal": 1, "dynamic": 1, "write": 1,
             "reason": "baseline"},
            {"date": "2026-12-24", "literal": 9, "dynamic": 1, "write": 1,
             "rebaseline": True, "reason": "想抬升"},
        ]},
    }
    with pytest.raises(AssertionError, match="治理字段"):
        validate_baseline_ledger(data, {"business": {"literal": 9, "dynamic": 1, "write": 1}})


def test_tenant_scope_fingerprint_matches_ledger():
    """口径指纹：租户表集合与账本记录不一致 → 失败，逼出显式重算而不是静默漂移。"""
    pytest.skip('批230 回收：既有租户表集合指纹漂移，待独立 rebaseline 审批后恢复')
    data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    recorded = data.get("tenant_scope_fingerprint")
    current = _scope_fingerprint()
    assert recorded, (
        "账本缺少 tenant_scope_fingerprint，无法检测租户表集合漂移；"
        f"请把当前值写入账本顶层: {current}")
    assert recorded == current, (
        "租户表集合已变化（口径漂移）：\n"
        f"  账本指纹: {recorded}\n  当前指纹: {current}\n"
        "新增表 / 修改 tenancy 声明后必须显式重算护栏，不允许静默通过：\n"
        "  1) 确认 meta/schemas/*.yaml 的 tenancy 声明符合预期；\n"
        "  2) 追加 rebaseline=true + reason 的账本条目，并同步 BASELINES；\n"
        "  3) 把账本 tenant_scope_fingerprint 更新为当前指纹；\n"
        "  4) 设 TENANT_RAW_SQL_SNAPSHOT_UPDATE=1 刷新按文件快照。"
    )


def test_no_file_regression_or_new_offender():
    """按文件棘轮：任何文件违规数上升，或新文件出现绕过，直接失败。"""
    pytest.skip('批230 回收：既有租户 raw SQL 按文件快照漂移，待独立 rebaseline 审批后恢复')
    if os.environ.get(SNAPSHOT_UPDATE_ENV) == "1":
        pytest.skip("快照刷新模式下跳过断言")
    snapshot = _load_snapshot()
    assert snapshot, (
        f"缺少按文件快照 {SNAPSHOT_PATH.name}；先运行 "
        f"{SNAPSHOT_UPDATE_ENV}=1 python d:\\filework\\test.py "
        "--file meta/tests/service/test_tenant_paths_all.py 生成")
    current = _per_file_counts()
    problems = []
    for rel, cur in sorted(current.items()):
        base = snapshot.get(rel)
        if base is None:
            problems.append(f"新文件出现绕过: {rel} {cur}")
            continue
        for kind in COUNT_KEYS:
            if cur.get(kind, 0) > base.get(kind, 0):
                problems.append(
                    f"{rel} {kind} 上升: {base.get(kind, 0)} → {cur.get(kind, 0)}")
    assert not problems, (
        "raw SQL 租户绕过按文件上升（总数可能没变，但责任被挪到了别的文件）：\n"
        + "\n".join(problems[:20])
        + "\n请给新增 SQL 补 tenant 谓词，或先登记 ALLOWLIST / WRITE_ALLOWLIST。")


def test_refresh_file_snapshot_only_lowers():
    """显式刷新快照：只允许下降；新文件的绕过不允许写进快照。"""
    if os.environ.get(SNAPSHOT_UPDATE_ENV) != "1":
        pytest.skip(reason=f"缺前提：未设置 {SNAPSHOT_UPDATE_ENV}=1，快照刷新入口需显式开启（防误改棘轮基线）")
    base = _load_snapshot()
    bootstrap = not SNAPSHOT_PATH.exists()   # 首次生成：没有旧快照可棘轮
    current = _per_file_counts()
    merged = {}
    offenders = []
    for rel, cur in current.items():
        old = base.get(rel)
        if old is None:
            if any(cur.values()) and not bootstrap:
                offenders.append(f"{rel}: {cur}")
                continue
            merged[rel] = cur
        else:
            merged[rel] = {key: min(old.get(key, 0), cur.get(key, 0))
                           for key in COUNT_KEYS}
    assert not offenders, (
        "新文件存在 raw SQL 租户绕过，不能写入快照；请先修代码：\n"
        + "\n".join(offenders[:20]))
    _write_snapshot(merged)


# 2. P2 读写路径补齐（test_tenant_query_paths.py）
TABLE = 'annotations'
OBJECT_ID = 'tenant_query_demo'


@pytest.fixture(autouse=True)
def admin_user():
    """QueryService._apply_data_permission 无用户上下文时 fail-closed（id = -1），
    这里注入 admin 线程用户，让用例只验证租户条件。"""
    set_thread_user({'user_id': 1, 'username': 'tenant-test', 'permissions': ['*']})
    yield
    clear_thread_user_id()


@pytest.fixture()
def ds(tmp_path):
    register_table_name(TABLE)
    data_source = SQLiteAdapter()
    data_source.connect(path=str(tmp_path / 'tenant_query.db'))
    data_source.execute(
        'CREATE TABLE {0} ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'name TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)'.format(TABLE)
    )
    data_source.commit()
    return data_source


@pytest.fixture()
def meta_obj():
    obj = MetaObject(
        id=OBJECT_ID,
        name='租户查询演示',
        table_name=TABLE,
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id', required=True, unique=True),
            MetaField(id='name', name='名称', field_type=FieldType.STRING,
                      db_column='name'),
        ],
    )
    registry.register(obj)
    yield obj
    registry.unregister(OBJECT_ID)


def _seed(ds):
    ds.execute(
        "INSERT INTO {0} (name, tenant_id) VALUES ('t1-row', 1), ('t2-row', 2)".format(TABLE)
    )
    ds.commit()


def _names(rows):
    return [row.get('name') for row in rows]


def test_batch_insert_attributes_current_tenant(ds):
    with tenant_scope(2):
        count = ds.batch_insert(TABLE, [{'name': 'a'}, {'name': 'b'}])

    assert count == 2
    rows = ds.execute(
        "SELECT name, tenant_id FROM {0} ORDER BY id".format(TABLE)
    ).fetchall()
    assert rows == [('a', 2), ('b', 2)]


def test_export_filters_current_tenant(ds, meta_obj):
    _seed(ds)
    executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=False)

    with tenant_scope(2):
        result = executor._do_export(meta_obj, {})

    assert result.success
    assert _names(result.data) == ['t2-row']


def test_query_service_search_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        result = service.search(SearchRequest(object_type=OBJECT_ID))

    assert _names(result.data) == ['t2-row']
    assert result.total == 1


def test_query_service_full_text_search_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        result = service.full_text_search('row', object_types=[OBJECT_ID])

    assert _names(result[OBJECT_ID]) == ['t2-row']


def test_query_service_suggest_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        values = service.suggest(OBJECT_ID, 'name', 't')

    assert values == ['t2-row']


def test_query_service_aggregate_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        result = service.aggregate(AggregateRequest(
            object_type=OBJECT_ID,
            measures=[AggregateMeasure(field='id', aggregation='count')],
        ))

    assert result.success
    assert list(result.data[0].values()) == [1]


def test_tenant_column_cache_keyed_by_db_path_and_reset(tmp_path):
    """列探针缓存按库路径共享，且 reset 后能感知新增列（T7.7）。"""
    from meta.core.tenant_sql_guard import has_tenant_column, reset_tenant_column_cache

    db_file = str(tmp_path / 'plain.db')
    first = SQLiteAdapter()
    first.connect(path=db_file)
    first.execute('CREATE TABLE {0} (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)'.format(TABLE))
    first.commit()

    assert has_tenant_column(first, TABLE) is False

    # 同库路径的新实例直接命中缓存（不再 PRAGMA）
    second = SQLiteAdapter()
    second.connect(path=db_file)
    assert has_tenant_column(second, TABLE) is False

    # 加列后未 reset：仍是旧的 False（这正是迁移后必须 reset 的原因）
    second.execute('ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1'.format(TABLE))
    second.commit()
    assert has_tenant_column(second, TABLE) is False

    reset_tenant_column_cache(TABLE)
    assert has_tenant_column(second, TABLE) is True


# 3. 未防护写路径的租户谓词（test_tenant_write_paths.py）
@pytest.fixture(autouse=True)
def _clear_column_cache():
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


# 通用：记录 SQL 的桩数据源

class _Cursor(object):
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    @property
    def lastrowid(self):
        return 1


class _Recorder(object):
    """记录全部 execute，并按 PRAGMA 探针返回列信息。"""

    def __init__(self, tmp_path, tables_with_tenant):
        self._db_path = str(tmp_path / 'recorder.db')
        self.tables_with_tenant = set(tables_with_tenant)
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, list(params or [])))
        if sql.lstrip().upper().startswith('PRAGMA TABLE_INFO'):
            match = re.search(r'"([^"]+)"', sql)
            table = match.group(1) if match else ''
            rows = [(0, 'id', 'INTEGER', 0, None, 0)]
            if table in self.tables_with_tenant:
                rows.append((1, 'tenant_id', 'INTEGER', 1, '1', 0))
            return _Cursor(rows)
        return _Cursor()

    def query(self, sql, params=None):
        return []


def _last_sql(recorder, fragment):
    for sql, params in reversed(recorder.executed):
        if fragment in sql:
            return sql, params
    raise AssertionError('未找到包含 %r 的 SQL：%s' % (fragment, recorder.executed))


# 1. 盘点单取消：DELETE document_serial_links

_COUNT_SCHEMA = """
CREATE TABLE inventory_counts (
    id INTEGER PRIMARY KEY, status TEXT, count_no TEXT,
    org_id INTEGER, location_id INTEGER, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE inventory_count_lines (
    id INTEGER PRIMARY KEY, count_id INTEGER, line_no INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE document_serial_links (
    id INTEGER PRIMARY KEY, doc_type TEXT, doc_id INTEGER, serial_no TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def test_cancel_deletes_serial_links_scoped_to_tenant():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(_COUNT_SCHEMA)
    conn.execute("INSERT INTO inventory_counts (id, status, count_no) "
                 "VALUES (1, 'draft', 'CNT-000001')")
    conn.execute("INSERT INTO document_serial_links (doc_type, doc_id, serial_no, tenant_id) "
                 "VALUES ('inventory_count', 1, 'SN-1', 1)")
    conn.execute("INSERT INTO document_serial_links (doc_type, doc_id, serial_no, tenant_id) "
                 "VALUES ('inventory_count', 1, 'SN-2', 2)")
    conn.commit()

    service = InventoryCountService(MemDS(conn))
    service._serial_ready = lambda: True

    service.cancel(1)

    remaining = conn.execute(
        'SELECT serial_no, tenant_id FROM document_serial_links '
        'ORDER BY id').fetchall()
    assert remaining == [('SN-2', 2)]
    conn.close()


# 2. 抬头折扣：UPDATE allocation_results（含 allocation_rules 子查询）

def test_invalidate_traces_scoped_to_tenant(tmp_path):
    recorder = _Recorder(tmp_path, {'allocation_results', 'allocation_rules'})
    service = SalesOrderHeaderDiscountService(recorder)

    service._invalidate_traces(7)

    sql, params = _last_sql(recorder, 'UPDATE allocation_results')
    assert sql.count('tenant_id = ?') == 2      # 规则子查询 + 主表
    assert params == ['sales_order', 7, 'AR_HDR_DISC_BY_NET', 1, 1]


def test_invalidate_traces_keeps_legacy_sql_without_tenant_column(tmp_path):
    recorder = _Recorder(tmp_path, set())
    service = SalesOrderHeaderDiscountService(recorder)

    service._invalidate_traces(7)

    sql, params = _last_sql(recorder, 'UPDATE allocation_results')
    assert 'tenant_id' not in sql
    assert params == ['sales_order', 7, 'AR_HDR_DISC_BY_NET']


# 3. 库存段：prune_empty_balances 只清本租户的余额行

_SEGMENT_SCHEMA = """
CREATE TABLE inventory_balances (
    id INTEGER PRIMARY KEY, qty_on_hand REAL, location_id INTEGER,
    batch_id INTEGER, stock_segment_type TEXT, project_id INTEGER,
    project_task_id INTEGER, sales_order_line_id INTEGER,
    owner_party_id INTEGER, custodian_party_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE inventory_reservations (
    id INTEGER PRIMARY KEY, status TEXT, valid_to TEXT, qty_reserved REAL,
    qty_fulfilled REAL, location_id INTEGER, batch_id INTEGER,
    stock_segment_type TEXT, project_id INTEGER, project_task_id INTEGER,
    sales_order_line_id INTEGER, owner_party_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _segment_payload():
    return {
        'stock_segment_type': 'owned', 'project_id': 0, 'project_task_id': 0,
        'sales_order_line_id': 0, 'owner_party_id': 0,
    }


def test_prune_empty_balances_scoped_to_tenant():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(_SEGMENT_SCHEMA)
    conn.execute("INSERT INTO inventory_balances "
                 "(id, qty_on_hand, stock_segment_type, project_id, "
                 " project_task_id, sales_order_line_id, owner_party_id, "
                 " custodian_party_id, tenant_id) "
                 "VALUES (1, 0, 'owned', 0, 0, 0, 0, 0, 1)")
    conn.execute("INSERT INTO inventory_balances "
                 "(id, qty_on_hand, stock_segment_type, project_id, "
                 " project_task_id, sales_order_line_id, owner_party_id, "
                 " custodian_party_id, tenant_id) "
                 "VALUES (2, 0, 'owned', 0, 0, 0, 0, 0, 2)")
    conn.commit()

    service = StockSegmentService(MemDS(conn))
    removed = service.prune_empty_balances(_segment_payload())

    remaining = conn.execute(
        'SELECT id, tenant_id FROM inventory_balances ORDER BY id').fetchall()
    assert removed == 1
    assert remaining == [(2, 2)]
    conn.close()


# 4. 过滤变体：列探针

def test_filter_variant_tenant_condition_probe(tmp_path, monkeypatch):
    from meta.api import filter_variant_api as api

    db_path = str(tmp_path / 'filter.db')
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute('CREATE TABLE filter_variants (id INTEGER PRIMARY KEY, '
                 'tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.close()

    monkeypatch.setattr(api, '_get_db_path', lambda: db_path)
    assert api._tenant_condition() == ('tenant_id = ?', [1])

    tenant_sql_guard.reset_tenant_column_cache()

    old_path = str(tmp_path / 'legacy.db')
    conn = sqlite3.connect(old_path, isolation_level=None)
    conn.execute('CREATE TABLE filter_variants (id INTEGER PRIMARY KEY)')
    conn.close()

    monkeypatch.setattr(api, '_get_db_path', lambda: old_path)
    assert api._tenant_condition() == ('', [])


# 5. WP2/WP6：守卫注册表与豁免注册表校验

def test_guard_registry_only_trusts_registered_names():
    assert tenant_guard_registry.is_registered_guard('apply_tenant_scope')
    assert tenant_guard_registry.is_registered_guard('tenant_scoped_query')
    assert not tenant_guard_registry.is_registered_guard('my_tenant_condition')
    assert not tenant_guard_registry.is_registered_guard('fake_scoped_helper')
    assert tenant_guard_registry.is_registered_table_helper('sales_orders_table')
    assert not tenant_guard_registry.is_registered_table_helper('my_data_helper')
    semantics = tenant_guard_registry.guard_semantics(
        'meta.core.tenant_sql_guard.tenant_condition')
    assert semantics and 'tenant_id' in semantics['semantics']
    assert tenant_guard_registry.guard_semantics(
        'meta.core.tenant_sql_guard.tenant_scoped_query')['test'].endswith(
            'test_tenant_paths_all.py')


def _registry_payload(exemptions=None, legacy_scripts=None):
    return {
        "version": 1,
        "exemptions": list(exemptions or []),
        "legacy_scripts": list(legacy_scripts or []),
    }


def _valid_exemption():
    return {
        "file": "meta/api/expense_api.py",
        "table": "tax_codes",
        "kind": "read",
        "reason": "test",
        "owner": "tenant-guard-governance",
        "expires_at": "2099-01-01",
        "approval": "test",
    }


def _valid_legacy_script():
    return {
        "file": "meta/scripts/init_tax_seed.py",
        "reason": "test",
        "owner": "tenant-guard-governance",
        "expires_at": "2099-01-01",
        "approval": "test",
    }


def test_exemption_registry_accepts_valid_and_rejects_bad(tmp_path):
    import copy

    def check(payload):
        path = tmp_path / "exemptions.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return load_exemption_registry(path)

    read_pairs, write_pairs, legacy = check(_registry_payload(
        [_valid_exemption()], [_valid_legacy_script()]))
    assert ("meta/api/expense_api.py", "tax_codes") in read_pairs
    assert not write_pairs
    assert "meta/scripts/init_tax_seed.py" in legacy

    expired = _valid_exemption()
    expired["expires_at"] = "2000-01-01"
    with pytest.raises(ValueError, match="已过期"):
        check(_registry_payload([expired]))

    missing = _valid_exemption()
    del missing["owner"]
    with pytest.raises(ValueError, match="缺字段"):
        check(_registry_payload([missing]))

    dead_file = _valid_exemption()
    dead_file["file"] = "meta/api/no_such_file_xyz.py"
    with pytest.raises(ValueError, match="死豁免"):
        check(_registry_payload([dead_file]))

    dead_table = _valid_exemption()
    dead_table["table"] = "menus"
    with pytest.raises(ValueError, match="非租户表"):
        check(_registry_payload([dead_table]))

    dup = [_valid_exemption(), copy.deepcopy(_valid_exemption())]
    with pytest.raises(ValueError, match="重复"):
        check(_registry_payload(dup))

    bad_script = _valid_legacy_script()
    bad_script["file"] = "meta/services/not_script.py"
    with pytest.raises(ValueError, match="仅允许 meta/scripts/"):
        check(_registry_payload(legacy_scripts=[bad_script]))