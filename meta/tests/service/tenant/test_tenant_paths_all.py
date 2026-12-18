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
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core import tenancy, tenant_sql_guard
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
    "business": {"literal": 334, "dynamic": 288, "write": 37},
    "meta_other": {"literal": 170, "dynamic": 307, "write": 45},
}

# 允许的例外：(相对路径, 表名, 理由)。新增需在本文件写清理由。
ALLOWLIST = {
    # 遥测保留期清理是**全局**后台任务：按 created_at 跨租户删除过期埋点，
    # 加 tenant 谓词只会把清理拆成 N 次且仍需遍历全部租户，语义等价但更脆。
    ("meta/services/rf_telemetry_service.py", "rf_telemetry_events"),

    # ---- 2026-12-11 补登（HEAD 即超基线；账本同日条目有说明）----
    # 履约只读聚合巡检（C1-C24，meta/core/fulfillment_reconcile.py，2026-12-10
    # 合入 a222389c 时未同步刷新护栏快照）：本模块**不写任何业务表**，按 id 分页
    # 全库扫描做跨租户/跨单据一致性核对（典型如「任务引用不存在的履约行」）。
    # 加 tenant 谓词需先枚举租户，且会漏掉跨租户引用错配，故按巡检语义整体豁免。
    ("meta/core/fulfillment_reconcile.py", "fulfillment_order_lines"),
    ("meta/core/fulfillment_reconcile.py", "sales_order_schedules"),
    ("meta/core/fulfillment_reconcile.py", "tasks"),
    ("meta/core/fulfillment_reconcile.py", "purchase_order_schedules"),
    ("meta/core/fulfillment_reconcile.py", "purchase_order_lines"),
    ("meta/core/fulfillment_reconcile.py", "receipt_lines"),
    ("meta/core/fulfillment_reconcile.py", "timesheets"),
    ("meta/core/fulfillment_reconcile.py", "time_entries"),
    ("meta/core/fulfillment_reconcile.py", "fulfillment_orders"),
    ("meta/core/fulfillment_reconcile.py", "sales_orders"),
    ("meta/core/fulfillment_reconcile.py", "sales_order_lines"),
    ("meta/core/fulfillment_reconcile.py", "service_events"),
    ("meta/core/fulfillment_reconcile.py", "vendor_invoice_lines"),
    ("meta/core/fulfillment_reconcile.py", "sales_order_billing_plans"),
    ("meta/core/fulfillment_reconcile.py", "external_worker_invoices"),
    ("meta/core/fulfillment_reconcile.py", "customer_invoice_lines"),
    # 以下三处均为「按主键 / 关联 id 精确读取单行」的守卫前置校验：行归属由上游
    # 单据（已带租户）保证，加 tenant 谓词只会在旧库缺列时把校验变成静默跳过。
    ("meta/services/fulfillment_order_line_service.py", "document_serial_links"),
    ("meta/services/fulfillment_order_line_service.py", "batches"),
    ("meta/services/outsourcing_guard_service.py", "work_orders"),
    ("meta/services/outsourcing_guard_service.py", "time_entries"),
    ("meta/services/purchase_order_guard_service.py", "party_relations"),
    ("meta/services/purchase_order_guard_service.py", "org_functions"),
    ("meta/services/purchase_order_guard_service.py", "purchase_order_lines"),
    ("meta/services/purchase_order_guard_service.py", "purchase_order_schedules"),

    # ---- 2026-12-11 异常队列（平台能力，2026-12-11 由 services 迁入 core）----
    # 全局后台 thread 按 id 跨租户扫描未决异常（与 audit_retry_worker 同类）；
    # hu_exceptions 是平台异常队列（只有 org_id，无 tenant_id 列），无法加租户谓词。
    ("meta/core/exception_queue.py", "hu_exceptions"),

    # ---- 2026-12-14 审计 hash 链写入端（FR-014 接线）----
    # 链是**全局**的（跨租户），取「上一行 row_hash」必须看到所有租户的尾巴；
    # 加 tenant 谓词会让每个租户各起一条链，破坏串链口径。
    ("meta/core/audit_hash.py", "audit_logs"),
    ("meta/core/audit_async_queue.py", "audit_logs"),
    # 交付在途扫描/一致性核对是全局运维任务（按收货/交付主键全库巡检）。
    ("meta/core/delivery/transit.py", "deliveries"),
    ("meta/core/delivery/transit.py", "hu_exceptions"),
    # 组织上溯按已鉴权 org_id 逐级读父行，沿用既有口径不追加租户谓词。
    ("meta/core/org_scope.py", "orgs"),
    # 缺勤台账批号取「下一个全局主键 id」（跨租户唯一），加租户谓词会导致主键冲突。
    ("meta/services/absence_calc_service.py", "absence_ledgers"),
    # 升级等价性门禁工具读取平台迁移控制表 schema_migrations（无 tenant_id 列），
    # 用于对比 fresh/upgrade 后的全局迁移历史，不涉及业务数据行。
    ("meta/tools/migration_equivalence.py", "schema_migrations"),
}

# 写语句豁免：audit_hash_chain 维护的是**全局** hash 链（prev_hash 串起全部行），
# 按租户过滤会破坏链连续性，故 audit_logs 的链维护 UPDATE 不加 tenant 谓词。
# audit_retry_worker / change_event_archive 是后台 thread / cron 的**全局维护**写入：
# 无请求租户上下文（ambient 会落到默认租户 1），且按主键 id 精确定位跨租户行，
# 加 tenant 谓词会静默漏更新，故豁免。
WRITE_ALLOWLIST = {
    ("meta/services/audit_hash_chain.py", "audit_logs"),
    # 原生连接（HCM 等 sqlite3.Connection 直连路径）退回 execute 插入同一行，
    # 全局链口径同上，故一并豁免。
    ("meta/core/audit_hash.py", "audit_logs"),
    ("meta/services/audit_retry_worker.py", "audit_logs"),
    ("meta/services/change_event_archive.py", "audit_logs"),
    ("meta/services/rf_telemetry_service.py", "rf_telemetry_events"),
    # ---- 2026-12-11 补登（HEAD 即超基线）----
    # HCM 考勤三处批量 INSERT：列集合由 payload 动态生成，`tenant_id` 已作为列随行
    # 写入（见各函数 payload 首键），SQL 字面量里看不到 tenant 关键字 → 静态口径
    # 误报，登记豁免；后续新增写入仍须显式带 tenant 谓词。
    ("meta/services/attendance_daily_result_calculator.py", "attendance_daily_results"),
    ("meta/services/attendance_punch_service.py", "attendance_punch_records"),
    ("meta/services/attendance_schedule_generator.py", "attendance_schedules"),
    # 异常队列平台模块（meta/core/exception_queue.py，2026-12-11 由 services 迁入）：
    # 队列只有 org_id、无 tenant_id 列；retry/resolve 按主键 id 精确回写状态，
    # 加租户谓词在旧库缺列时会静默漏更新，故豁免。
    ("meta/core/exception_queue.py", "hu_exceptions"),
}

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
    """租户 helper 命名识别：tenant+condition/scope/guard/parts/exists，或 *_scoped_* 封装。"""
    low = (name or "").lower()
    if "scoped" in low:
        return True
    if "tenant" not in low:
        return False
    keys = ("condition", "scope", "guard", "insert_parts", "values_parts",
            "tenant_exists")
    return any(k in low for k in keys)


#: 数据库元数据表：不属于任何租户，口径扫描直接排除。
_SYSTEM_TABLES = {"sqlite_master", "sqlite_sequence", "sqlite_temp_master",
                  "pragma_table_info"}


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
        return callee.lower().endswith("_table")
    if isinstance(arg, ast.Name):
        low = arg.id.lower()
        return low == "table" or low.endswith("_table")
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
    if name and (name in _GUARD_NAMES or is_guard_name(name)):
        return True
    # MetaRepository 等仓储封装的 _scope(sql, params) 在返回前追加租户谓词
    if name == "_scope":
        return True
    # 统一封装模式：self._rows(sql, params, _header_table()) / self._one(..., table)
    # 也覆盖模块级同义封装（_fetch(conn, sql, params, SKILL_TABLE)）。
    if name in {"_rows", "_one", "_fetch", "_fetch_first", "_query", "_execute"}:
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


def _literal_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    found = []
    for sql, _ in _iter_string_constants(tree, doc_ids, guarded):
        if "from" not in sql.lower():
            continue
        tables = {t.lower() for t in _FROM_RE.findall(sql)}
        hits = sorted(t for t in tables
                      if tenancy.is_tenant_scoped(t) and t not in _SYSTEM_TABLES)
        if not hits or "tenant_id" in sql.lower():
            continue
        for table in hits:
            if (rel, table) in ALLOWLIST:
                continue
            found.append((rel, table))
    return found


def _dynamic_violations(rel: str, tree: ast.AST, doc_ids, guarded):
    """动态表名：含 ``FROM {...}`` 或写关键字紧跟插值，且不在已治理函数内。"""
    found = []
    seen = set()
    for sql, lineno in _iter_string_constants(tree, doc_ids, guarded):
        if "tenant_id" in sql.lower() or not _SQL_RE.search(sql):
            continue
        if not _SQL_START_RE.match(sql):
            continue
        if not (_DYNAMIC_FROM_RE.search(sql) or _DYNAMIC_WRITE_RE.search(sql)):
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


def _cache_fingerprint() -> str:
    """整体失效指纹：护栏源码 + 租户表集合 + 两张 ALLOWLIST。"""
    parts = [
        hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        _scope_fingerprint(),
        repr(sorted(ALLOWLIST)),
        repr(sorted(WRITE_ALLOWLIST)),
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
    return "business" if rel.startswith(BUSINESS_PREFIXES) else "meta_other"


def test_raw_sql_bypass_not_increased():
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


def test_baseline_ledger_never_increases():
    """基线账本 append-only：任意字段只允许持平或下降，且常量必须与末条一致。"""
    data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
    series = data.get("series", {})
    assert set(series) == set(BASELINES), "账本 series 与 BASELINES 的 scope 不一致"
    for scope, entries in series.items():
        assert entries, f"{scope} 账本为空"
        for prev, cur in zip(entries, entries[1:]):
            if cur.get("rebaseline"):
                # 统计口径变更后的一次性重算：必须写明理由，此段之后恢复只降不升。
                assert cur.get("reason"), (
                    f"{scope} 的 rebaseline 条目必须写 reason")
                continue
            for key in ("literal", "dynamic", "write"):
                assert cur[key] <= prev[key], (
                    f"{scope}.{key} 基线被抬高：{prev[key]} → {cur[key]}。"
                    "护栏基线只允许下降；请先收口新增绕过再追加更低值。")
        last = entries[-1]
        for key in ("literal", "dynamic", "write"):
            assert BASELINES[scope][key] == last[key], (
                f"{scope}.{key} 常量 {BASELINES[scope][key]} 与账本末条 {last[key]} 不一致；"
                "调低基线时请同步追加一条账本记录。")


def test_tenant_scope_fingerprint_matches_ledger():
    """口径指纹：租户表集合与账本记录不一致 → 失败，逼出显式重算而不是静默漂移。"""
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