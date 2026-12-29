#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_db_ssot.py - PG/SQLite SSOT 漂移扫描器（Phase 1.6 WP1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.4、§3.11.5.3 WP1

职责:
- 以确定性规则扫描运行时/业务/脚本代码中的后端专有泄漏与重复事实；
- 与冻结基线 db_ssot_baseline.json 比较，基线只降不升；
- 输出稳定排序结果，供本地与 CI 门禁消费。

规则:
  R1 通用核心 import PG 专有模块（白名单 provider/profile 外）
  R2 运行时/业务层 import meta.tests.*
  R3 白名单外后端字面量分支（==/!= 'pg'/'sqlite'/'postgresql'/'sqlite3'、
     ==/!= BACKEND_PG/SQLITE、_is_pg）
  R4 硬编码生成物/快照名（generated_schema.sql/generated_schema_pg.sql/generated_rls.sql）
  R5 硬编码后端 env/DSN/租户 env 字面量
  R6 adapter 内未登记翻译/正则项（re.compile / *_PATTERNS）
  R7 运行时读取测试命名空间 env 字面量
  WP11.4 后端专有模块白名单生效扫描：provider 目录成员或文件名含 pg/sqlite
     的中性路径模块必须登记在 BACKEND_SPECIFIC_MODULE_ALLOWLIST（零容忍）

退出码:
  0 - 检查通过 / 基线更新成功
  1 - 发现新增违规、基线僵尸条目，或拒绝放宽基线
  2 - 用法/配置/基线格式错误

用法:
  python scripts/check_db_ssot.py --check
  python scripts/check_db_ssot.py --check --format json
  python scripts/check_db_ssot.py --update-baseline --reason "WPx: remove fixed entries"
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
DEFAULT_BASELINE_REL = "docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json"
SCHEMA_VERSION = 1
SNAPSHOT_DATE = "2026-12-28"

SCAN_ROOTS = (
    "meta/core",
    "meta/services",
    "meta/api",
    "meta/tools",
    "meta/server.py",
    "scripts",
)
RUNTIME_ROOTS = (
    "meta/core",
    "meta/services",
    "meta/api",
    "meta/tools",
    "meta/server.py",
)
EXCLUDED_DIRS = {
    "__pycache__",
    ".venv",
    ".git",
    "node_modules",
    "test_temp",
}

PROVIDER_DIRS = (
    "backend_profiles",
    "dialect_strategies",
    "schema_ddl",
    "migration_providers",
    "isolation_providers",
    "ops_providers",
    "runtime_providers",
)

ALLOWLIST_REL = "meta/core/backend_profiles/__init__.py"
ALLOWLIST_CONST_NAME = "BACKEND_SPECIFIC_MODULE_ALLOWLIST"
BACKEND_STEM_RE = re.compile(r"(?:^|_)(?:pg|sqlite)(?:_|$)")

PG_IMPORT_MODULES = {
    "meta.core.pg_rls",
    "meta.core.pg_ops",
    "meta.core.backend_profiles.pg",
    "meta.core.dialect_strategies.pg",
    "meta.core.schema_ddl.pg",
    "meta.core.migration_providers.pg",
    "meta.core.isolation_providers.pg",
    "meta.core.ops_providers.pg",
    "meta.core.ops_providers.pg_ops",
    "meta.core.runtime_providers.pg",
}

PG_IMPORT_ALLOWED_EXACT = {
    "meta/core/pg_rls.py",
    "meta/core/pg_ops.py",
    "meta/core/backend_profiles/pg.py",
    "meta/core/dialect_strategies/pg.py",
    "meta/core/schema_ddl/pg.py",
    "meta/core/migration_providers/pg.py",
    "meta/core/isolation_providers/pg.py",
    "meta/core/ops_providers/pg.py",
    "meta/core/ops_providers/pg_ops.py",
    "meta/core/runtime_providers/pg.py",
}

BACKEND_LITERALS = {"pg", "sqlite", "postgresql", "sqlite3"}
BACKEND_CONSTANTS = {"BACKEND_PG", "BACKEND_SQLITE"}

GENERATED_NAMES = (
    "generated_schema_pg.sql",
    "generated_schema.sql",
    "generated_rls.sql",
)

ENV_LITERALS = {
    "DB_BACKEND",
    "TEST_DB_BACKEND",
    "PG_DSN",
    "PG_TEST_DSN",
    "TEST_PG_DSN",
    "PG_TEST_COMPAT",
    "PG_TEST_DSN_ALLOW_NON_TEST",
    "PG_TEST_STATEMENT_TIMEOUT_MS",
    "PG_TEST_SCHEMA_TTL_HOURS",
    "PG_TEST_APP_NAME",
    "SQLITE_DB_PATH",
    "ARCH_DB_PATH",
    "SQLITE_DB_DIR",
    "META_MIGRATOR_DSN",
    "META_APP_DSN",
    "META_OPS_DSN",
    "TENANT_REQUIRE_CONTEXT",
    "TENANT_SQL_REWRITE",
    "TENANT_GUARD_STRICT",
    "PGAPPNAME",
    "PGDATABASE",
    "PGHOST",
    "PGPORT",
    "PGUSER",
    "PGPASSWORD",
}
ENV_LITERAL_PATTERNS = (
    re.compile(r"^PG_TEST_[A-Z0-9_]+$"),
    re.compile(r"^META_[A-Z0-9_]+_DSN$"),
)
TEST_ENV_LITERALS = {"TEST_DB_BACKEND", "TEST_PG_DSN"}
TEST_ENV_PATTERN = re.compile(r"^PG_TEST_[A-Z0-9_]+$")

R6_FILES = {
    "meta/core/sql_adapters.py",
    "meta/core/db_backends.py",
}

R4_ALLOWED_EXACT = {
    "meta/core/db_backends.py",
    "meta/core/schema_generator.py",
    "meta/core/backend_contracts.py",
    "scripts/gen_rls_policies.py",
    "scripts/check_db_ssot.py",
}

R3_ALLOWED_EXACT = {
    "meta/core/db_backends.py",
    "meta/core/backend_contracts.py",
    "meta/core/pg_rls.py",
    "meta/core/pg_ops.py",
    "scripts/test_entry.py",
    "scripts/lint_tests.py",
    "scripts/check_db_ssot.py",
}

R5_ALLOWED_EXACT = {
    "meta/core/backend_contracts.py",
    "scripts/check_db_ssot.py",
}

R7_ALLOWED_EXACT = {
    "meta/core/db_backends.py",
    "meta/core/backend_contracts.py",
    "scripts/test_entry.py",
    "scripts/lint_tests.py",
    "scripts/pg_baseline_drift_screen.py",
    "scripts/check_db_ssot.py",
}

RULE_DESCRIPTIONS: Dict[str, str] = {
    "R1": "通用核心 import PG 专有模块（白名单 provider/profile 外）",
    "R2": "运行时/业务层 import meta.tests.*",
    "R3": "白名单外后端字面量分支",
    "R4": "硬编码生成物/快照名",
    "R5": "硬编码后端 env/DSN/租户 env 字面量",
    "R6": "adapter 内未登记翻译/正则项",
    "R7": "运行时读取测试命名空间 env 字面量",
}

ENTRY_REQUIRED_FIELDS = (
    "rule",
    "file",
    "key",
    "category",
    "reason",
    "owner",
    "removal_phase",
    "line_at_snapshot",
)

EVIDENCE_ANCHORS: Tuple[Dict[str, str], ...] = (
    {
        "id": "S1",
        "anchor": "meta/core/db_backends.py:33",
        "rule": "R1",
        "note": "通用契约核心反向 import PG 专有模块；PG env/角色 DSN 迁入 backend_profiles/pg.py",
    },
    {
        "id": "S2",
        "anchor": "meta/core/schema_generator.py:458-500",
        "rule": "R3/R4",
        "note": "双份类型映射与 dialect 分支、PG enum CHECK 静默省略；迁入 SchemaDDLProvider",
    },
    {
        "id": "S3",
        "anchor": "meta/core/sql_adapters.py:53-59",
        "rule": "R6",
        "note": "运行时/迁移禁用规则漂移（RESET/DISCARD）；合并为 DialectStrategy 单一规则源",
    },
    {
        "id": "S4",
        "anchor": "meta/core/datasource.py:754-759",
        "rule": "R2/R7",
        "note": "运行时工厂 import 测试包并读取 TEST_DB_BACKEND；改显式 override 注册",
    },
    {
        "id": "S5",
        "anchor": "meta/core/migration_runner.py:124-152",
        "rule": "R4/R5",
        "note": "迁移基线路径/锁 env/迁移表硬编码；迁入 MigrationProvider",
    },
    {
        "id": "S6",
        "anchor": "meta/core/db_path.py:30",
        "rule": "R5",
        "note": "SQLite 路径/租户 env 字面量多处重复；收口到 db_path/profile 常量",
    },
    {
        "id": "S7",
        "anchor": "meta/core/db_backends.py:637-15910",
        "rule": "R6",
        "note": "1.5 万行手工测试清单元组；改 per-backend manifest 生成物",
    },
    {
        "id": "S8",
        "anchor": "meta/core/pg_ops.py:628",
        "rule": "R1/R4",
        "note": "通用 dispatch_backend 位于 PG 命名模块；新增 db_ops 门面与 OpsProvider",
    },
    {
        "id": "S9",
        "anchor": "meta/tools/sync_schema.py:35-36",
        "rule": "R4",
        "note": "硬编码两份快照名；改 schema_snapshot_path 循环 active profile",
    },
    {
        "id": "S10",
        "anchor": ".github/workflows/tests.yml:178-234",
        "rule": "R3",
        "note": "strict job 非阻塞与手工清单；manifest 派生 + 转正计划",
    },
)


# ---------------------------------------------------------------------------
# 路径/规则辅助
# ---------------------------------------------------------------------------

def _in_provider_dir(rel: str) -> bool:
    parts = Path(rel).parts
    if len(parts) < 4:
        return False
    return (
        parts[0] == "meta"
        and parts[1] == "core"
        and parts[2] in PROVIDER_DIRS
    )


def _module_name_from_rel(rel: str) -> str:
    path = Path(rel)
    if path.suffix == ".py":
        path = path.with_suffix("")
    parts = list(path.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_backend_specific_candidate(rel: str) -> bool:
    """WP11.4 候选判定：provider 目录成员或文件名 stem 含 pg/sqlite。"""
    path = Path(rel)
    if not rel.endswith(".py") or path.name == "__init__.py":
        return False
    if _in_provider_dir(rel):
        return True
    return bool(BACKEND_STEM_RE.search(path.stem))


def _load_backend_allowlist(root: Path) -> set:
    path = Path(root) / ALLOWLIST_REL
    if not path.is_file():
        return set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="ignore"))
    except (OSError, SyntaxError):
        return set()
    modules: set = set()
    for node in ast.walk(tree):
        value = None
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == ALLOWLIST_CONST_NAME
        ):
            value = node.value
        elif isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == ALLOWLIST_CONST_NAME
                for target in node.targets
            ):
                value = node.value
        if not isinstance(value, (ast.Tuple, ast.List)):
            continue
        for element in value.elts:
            if not isinstance(element, ast.Dict):
                continue
            for key_node, val_node in zip(element.keys, element.values):
                if (
                    isinstance(key_node, ast.Constant)
                    and key_node.value == "module"
                    and isinstance(val_node, ast.Constant)
                    and isinstance(val_node.value, str)
                ):
                    modules.add(val_node.value)
    return modules


def scan_unlisted_backend_modules(root: Path) -> List[Dict[str, str]]:
    """扫描未登记在 BACKEND_SPECIFIC_MODULE_ALLOWLIST 的后端专有模块。"""
    root = Path(root)
    allowlist = _load_backend_allowlist(root)
    unlisted: List[Dict[str, str]] = []
    for path in _iter_scan_files(root):
        rel = path.relative_to(root).as_posix()
        if not _is_backend_specific_candidate(rel):
            continue
        module = _module_name_from_rel(rel)
        if module not in allowlist:
            unlisted.append({"module": module, "file": rel})
    return sorted(unlisted, key=lambda item: (item["module"], item["file"]))


def _is_pg_provider_file(rel: str) -> bool:
    if rel in PG_IMPORT_ALLOWED_EXACT:
        return True
    parts = Path(rel).parts
    if len(parts) < 4:
        return False
    if not (parts[0] == "meta" and parts[1] == "core" and parts[2] in PROVIDER_DIRS):
        return False
    name = parts[-1]
    return name == "pg.py" or name.startswith("pg_")


def _r1_allowed(rel: str) -> bool:
    return _is_pg_provider_file(rel)


def _r2_allowed(rel: str) -> bool:
    return not any(rel == root or rel.startswith(root + "/") for root in RUNTIME_ROOTS)


def _r3_allowed(rel: str) -> bool:
    return (
        rel in R3_ALLOWED_EXACT
        or _in_provider_dir(rel)
        or rel.startswith("meta/tests/")
    )


def _r4_allowed(rel: str) -> bool:
    return (
        rel in R4_ALLOWED_EXACT
        or _in_provider_dir(rel)
        or rel.startswith("meta/tests/")
    )


def _r5_allowed(rel: str) -> bool:
    return (
        rel in R5_ALLOWED_EXACT
        or _in_provider_dir(rel)
        or rel.startswith("meta/tests/")
    )


def _r7_allowed(rel: str) -> bool:
    return (
        rel in R7_ALLOWED_EXACT
        or _in_provider_dir(rel)
        or rel.startswith("meta/tests/")
    )


def _r7_in_scope(rel: str) -> bool:
    return any(rel == root or rel.startswith(root + "/") for root in RUNTIME_ROOTS)


def _normalize_snippet(line: str) -> str:
    return " ".join(line.strip().split())


def _hash10(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def _line_snippet(lines: Sequence[str], lineno: int) -> str:
    if 1 <= lineno <= len(lines):
        return _normalize_snippet(lines[lineno - 1])
    return ""


def _module_package(rel: str) -> str:
    parts = list(Path(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    else:
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_import_from(rel: str, node: ast.ImportFrom) -> str:
    if node.level <= 0:
        return node.module or ""
    package = _module_package(rel)
    parts = package.split(".") if package else []
    if node.level > 1:
        parts = parts[: -(node.level - 1)]
    prefix = ".".join(parts)
    if node.module:
        return f"{prefix}.{node.module}" if prefix else node.module
    return prefix


def _is_docstring_node(node: ast.AST, docstring_ids: set) -> bool:
    return id(node) in docstring_ids


def _collect_docstring_ids(tree: ast.AST) -> set:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None) or []
            if body and isinstance(body[0], ast.Expr):
                value = body[0].value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    ids.add(id(value))
    return ids


def _backend_literal_detail(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        if node.value in BACKEND_LITERALS:
            return "'%s'" % node.value
        return None
    if isinstance(node, ast.Name) and node.id in BACKEND_CONSTANTS:
        return node.id
    if isinstance(node, ast.Attribute) and node.attr in BACKEND_CONSTANTS:
        return node.attr
    return None


def _env_literal_match(value: str) -> bool:
    if value in ENV_LITERALS:
        return True
    for pattern in ENV_LITERAL_PATTERNS:
        if pattern.match(value):
            return True
    return False


def _test_env_literal_match(value: str) -> bool:
    return value in TEST_ENV_LITERALS or bool(TEST_ENV_PATTERN.match(value))


# ---------------------------------------------------------------------------
# 扫描实现
# ---------------------------------------------------------------------------

def _scan_ast(rel: str, tree: ast.AST, lines: Sequence[str]) -> List[Dict[str, Any]]:
    matches: List[Dict[str, Any]] = []
    docstring_ids: set = set()
    allow_r1 = _r1_allowed(rel)
    allow_r2 = _r2_allowed(rel)
    allow_r3 = _r3_allowed(rel)
    allow_r4 = _r4_allowed(rel)
    allow_r5 = _r5_allowed(rel)
    allow_r7 = _r7_allowed(rel)
    in_r7_scope = _r7_in_scope(rel)
    scan_r6 = rel in R6_FILES

    def add(rule: str, lineno: int, category: str, detail: str) -> None:
        matches.append({
            "rule": rule,
            "lineno": lineno,
            "category": category,
            "detail": detail,
        })

    r3_lines: Dict[int, str] = {}
    for node in ast.walk(tree):
        # 记录 docstring 常量 id（父节点先于子节点被访问，无需预遍历）
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None) or []
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_ids.add(id(body[0].value))

        # R1 / R2: imports
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name
                if not allow_r1 and module in PG_IMPORT_MODULES:
                    add("R1", node.lineno, "pg_import", module)
                if (
                    not allow_r2
                    and (module == "meta.tests" or module.startswith("meta.tests."))
                ):
                    add("R2", node.lineno, "test_import", module)
            continue
        if isinstance(node, ast.ImportFrom):
            module = _resolve_import_from(rel, node)
            names = [alias.name for alias in node.names if alias.name and alias.name != "*"]
            if not allow_r1:
                candidates: List[Tuple[str, str]] = []
                if module in PG_IMPORT_MODULES:
                    for name in names or [""]:
                        candidates.append((module, name))
                for name in names:
                    candidate = f"{module}.{name}" if module else name
                    if candidate in PG_IMPORT_MODULES:
                        candidates.append((candidate, name))
                if candidates:
                    seen = set()
                    for pg_module, symbol in candidates:
                        detail = pg_module if not symbol else f"{pg_module}:{symbol}"
                        if detail in seen:
                            continue
                        seen.add(detail)
                        add("R1", node.lineno, "pg_import", detail)
            if not allow_r2:
                if module == "meta.tests" or module.startswith("meta.tests."):
                    detail = module if not names else f"{module}:{','.join(names)}"
                    add("R2", node.lineno, "test_import", detail)
                elif module:
                    for name in names:
                        candidate = f"{module}.{name}"
                        if candidate == "meta.tests" or candidate.startswith("meta.tests."):
                            add("R2", node.lineno, "test_import", candidate)
            continue

        # R3: backend literal branches
        if isinstance(node, ast.Compare):
            for op, right in zip(node.ops, node.comparators):
                if not isinstance(op, (ast.Eq, ast.NotEq)):
                    continue
                if _backend_literal_detail(node.left) or _backend_literal_detail(right):
                    r3_lines[node.lineno] = _line_snippet(lines, node.lineno)
            continue
        if isinstance(node, ast.Name) and node.id == "_is_pg":
            r3_lines[node.lineno] = _line_snippet(lines, node.lineno)
            continue

        # R4 / R5 / R7: string constants
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _is_docstring_node(node, docstring_ids):
                continue
            value = node.value
            snippet = _line_snippet(lines, node.lineno)
            if not allow_r4:
                for name in GENERATED_NAMES:
                    if name in value:
                        add("R4", node.lineno, "snapshot_literal", f"{name}:{_hash10(snippet)}")
            if not allow_r5 and _env_literal_match(value):
                add("R5", node.lineno, "env_literal", f"{value}:{_hash10(snippet)}")
            if in_r7_scope and not allow_r7 and _test_env_literal_match(value):
                add("R7", node.lineno, "test_env_read", f"{value}:{_hash10(snippet)}")
            continue

        # R6: dialect regex/rules
        if scan_r6:
            if isinstance(node, ast.Call):
                func = node.func
                if (
                    isinstance(func, ast.Attribute)
                    and func.attr == "compile"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "re"
                ):
                    snippet = _line_snippet(lines, node.lineno)
                    add("R6", node.lineno, "dialect_regex", f"re.compile:{_hash10(snippet)}")
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and "PATTERNS" in target.id:
                        snippet = _line_snippet(lines, node.lineno)
                        add(
                            "R6",
                            node.lineno,
                            "dialect_regex",
                            f"assignment:{target.id}:{_hash10(snippet)}",
                        )
            elif isinstance(node, ast.AnnAssign):
                target = node.target
                if isinstance(target, ast.Name) and "PATTERNS" in target.id:
                    snippet = _line_snippet(lines, node.lineno)
                    add(
                        "R6",
                        node.lineno,
                        "dialect_regex",
                        f"assignment:{target.id}:{_hash10(snippet)}",
                    )

    if not allow_r3:
        for lineno in sorted(r3_lines):
            snippet = r3_lines[lineno]
            add("R3", lineno, "backend_branch", f"{_hash10(snippet)}:{snippet[:120]}")

    return matches

_R1_TEXT_RE = re.compile(r"\b(?:from|import)\s+(meta\.core\.(?:pg_rls|pg_ops|backend_profiles\.pg))\b")
_R2_TEXT_RE = re.compile(r"\b(?:from|import)\s+(meta\.tests(?:\.[A-Za-z0-9_]+)*)\b")
_R3_TEXT_RE = re.compile(
    r"(?:==|!=)\s*(?:['\"](?:pg|sqlite|postgresql|sqlite3)['\"]|BACKEND_(?:PG|SQLITE)\b)"
    r"|\b_is_pg\b"
)
_STRING_RE = re.compile(r"['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]")
_R6_COMPILE_RE = re.compile(r"\bre\.compile\s*\(")
_R6_ASSIGN_RE = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*PATTERNS[A-Za-z0-9_]*\s*(?::[^=]+)?=")


def _scan_text_fallback(rel: str, text: str) -> List[Dict[str, Any]]:
    """AST 解析失败时的文本兜底（保持确定性，仅覆盖可正则识别的模式）。"""
    matches: List[Dict[str, Any]] = []
    lines = text.splitlines()

    def add(rule: str, lineno: int, category: str, detail: str) -> None:
        matches.append({
            "rule": rule,
            "lineno": lineno,
            "category": category,
            "detail": detail,
        })

    for lineno, line in enumerate(lines, 1):
        snippet = _normalize_snippet(line)
        if not _r1_allowed(rel):
            for matched in _R1_TEXT_RE.finditer(line):
                add("R1", lineno, "pg_import", matched.group(1))
        if not _r2_allowed(rel):
            for matched in _R2_TEXT_RE.finditer(line):
                add("R2", lineno, "test_import", matched.group(1))
        if not _r3_allowed(rel) and _R3_TEXT_RE.search(line):
            add("R3", lineno, "backend_branch", f"{_hash10(snippet)}:{snippet[:120]}")
        if not _r4_allowed(rel):
            for name in GENERATED_NAMES:
                if name in line:
                    add("R4", lineno, "snapshot_literal", f"{name}:{_hash10(snippet)}")
        if not _r5_allowed(rel):
            for value in _STRING_RE.findall(line):
                if _env_literal_match(value):
                    add("R5", lineno, "env_literal", f"{value}:{_hash10(snippet)}")
        if _r7_in_scope(rel) and not _r7_allowed(rel):
            for value in _STRING_RE.findall(line):
                if _test_env_literal_match(value):
                    add("R7", lineno, "test_env_read", f"{value}:{_hash10(snippet)}")
        if rel in R6_FILES:
            if _R6_COMPILE_RE.search(line):
                add("R6", lineno, "dialect_regex", f"re.compile:{_hash10(snippet)}")
            if _R6_ASSIGN_RE.match(line):
                target = line.split("=", 1)[0].split(":")[0].strip()
                add("R6", lineno, "dialect_regex", f"assignment:{target}:{_hash10(snippet)}")
    return matches


_QUICK_TOKENS = (
    "pg",
    "sqlite",
    "postgres",
    "meta.tests",
    "generated_",
    "backend_",
    "_is_pg",
    "test_db",
    "test_pg",
    "tenant_",
    "db_backend",
    "arch_db",
    "meta_",
)


def scan_source(rel: str, text: str) -> List[Dict[str, Any]]:
    """扫描单个源文件文本，返回未加 key 的原始匹配列表（纯函数，可测试）。"""
    if rel not in R6_FILES and not any(token in text.lower() for token in _QUICK_TOKENS):
        return []
    lines = text.splitlines()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _scan_text_fallback(rel, text)
    return _scan_ast(rel, tree, lines)


# ---------------------------------------------------------------------------
# 元数据默认值（基线初始冻结用；后续更新保留既有条目元数据）
# ---------------------------------------------------------------------------

def _default_metadata(rule: str, rel: str, category: str) -> Tuple[str, str, str]:
    owner = "platform-core"
    if rule == "R1":
        reason = "通用/消费模块直接 import PG 专有模块，应经 profile/provider 注入"
        if rel == "meta/core/db_backends.py":
            phase = "Phase 2 (WP2.1)"
        elif rel == "meta/core/migration_runner.py":
            phase = "Phase 6 (WP6.1)"
        elif rel == "meta/core/schema_generator.py":
            phase = "Phase 5 (WP5.1)"
        elif rel == "meta/core/sql_adapters.py":
            phase = "Phase 2/9 (WP2.5/WP9.1)"
        elif rel.startswith("scripts/"):
            phase = "Phase 7 (WP7.3)"
        else:
            phase = "Phase 2 (WP2)"
        return reason, owner, phase
    if rule == "R2":
        reason = "运行时/业务层反向 import 测试包，应经显式测试入口/override 注入"
        if rel == "meta/core/datasource.py":
            phase = "Phase 3 (WP3.1)"
        elif rel == "meta/tools/layering_domain_guard.py":
            phase = "Phase 11 (WP11.4)"
        else:
            phase = "Phase 3 (WP3.4)"
        return reason, owner, phase
    if rule == "R3":
        reason = "白名单外后端字面量分支，应经 profile/provider/能力位分派"
        if rel in {
            "meta/core/app_builder.py",
            "meta/core/server.py",
            "meta/core/db_health_monitor.py",
        }:
            phase = "Phase 7 (WP7.1)"
        elif rel == "meta/core/datasource.py":
            phase = "Phase 3 (WP3.1)"
        elif rel == "meta/core/migration_runner.py":
            phase = "Phase 6 (WP6.1)"
        elif rel == "meta/core/schema_generator.py":
            phase = "Phase 5 (WP5.1)"
        elif rel in {"meta/tools/sync_schema.py", "meta/tools/drift_check.py"}:
            phase = "Phase 5 (WP5.4)"
        elif rel in {
            "scripts/backup_db.py",
            "scripts/recover_db.py",
            "scripts/service_manager.py",
        }:
            phase = "Phase 7 (WP7.3)"
        else:
            phase = "Phase 11 (WP11.4)"
        return reason, owner, phase
    if rule == "R4":
        reason = "硬编码快照/生成物路径，应经 schema_snapshot_path/profile 注册表解析"
        if rel == "meta/core/migration_runner.py":
            phase = "Phase 6 (WP6.1)"
        elif rel == "meta/core/pg_ops.py":
            phase = "Phase 7 (WP7.2)"
        else:
            phase = "Phase 5 (WP5.4)"
        return reason, owner, phase
    if rule == "R5":
        reason = "硬编码后端 env/DSN/租户键字面量，应从契约常量/profile 派生"
        if rel == "meta/core/db_backends.py":
            phase = "Phase 2 (WP2.2/WP2.3)"
        elif rel == "meta/core/sql_adapters.py":
            phase = "Phase 2/8 (WP2.5/WP8.2)"
        elif rel == "meta/core/migration_runner.py":
            phase = "Phase 6/8 (WP6.1/WP8.3)"
        elif rel == "meta/core/pg_ops.py":
            phase = "Phase 7 (WP7.2)"
        elif rel == "meta/core/db_path.py":
            phase = "Phase 8 (WP8.1)"
        elif rel in {
            "meta/core/tenant_context.py",
            "meta/core/tenant_sql_rewriter.py",
            "meta/core/tenant_sql_guard.py",
        }:
            phase = "Phase 8 (WP8.2)"
        elif rel == "scripts/lint_tests.py":
            phase = "Phase 4/8 (WP4.3/WP8.3)"
        else:
            phase = "Phase 8 (WP8.3)"
        return reason, owner, phase
    if rule == "R6":
        reason = "adapter 内正则/规则未登记到 DialectStrategy/manifest 单一来源"
        if rel == "meta/core/db_backends.py":
            phase = "Phase 4/6 (WP4.1/WP6.2)"
        else:
            phase = "Phase 9 (WP9.1)"
        return reason, owner, phase
    if rule == "R7":
        reason = "运行时核心读取测试命名空间 env 字面量，应移入测试入口/provider"
        phase = "Phase 3 (WP3.2)"
        return reason, owner, phase
    return "未登记 SSOT 违规", owner, "Phase 1.6"


def _build_entry(
    root: Path,
    rel: str,
    item: Mapping[str, Any],
    key: str,
) -> Dict[str, Any]:
    reason, owner, phase = _default_metadata(str(item["rule"]), rel, str(item["category"]))
    return {
        "rule": item["rule"],
        "file": rel,
        "key": key,
        "category": item["category"],
        "reason": reason,
        "owner": owner,
        "removal_phase": phase,
        "line_at_snapshot": item["lineno"],
    }


def _iter_scan_files(root: Path) -> List[Path]:
    files: List[Path] = []
    scanner_path = (root / "scripts" / "check_db_ssot.py").resolve()
    for rel_root in SCAN_ROOTS:
        base = root / rel_root
        if base.is_file():
            files.append(base)
            continue
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            rel_parts = path.relative_to(root).parts
            if any(part in EXCLUDED_DIRS for part in rel_parts):
                continue
            if path.resolve() == scanner_path:
                continue
            files.append(path)
    return sorted(set(files), key=lambda p: p.relative_to(root).as_posix())


def scan_file(root: Path, path: Path) -> List[Dict[str, Any]]:
    rel = path.relative_to(root).as_posix()
    text = path.read_text(encoding="utf-8-sig", errors="ignore")
    raw = scan_source(rel, text)
    entries: List[Dict[str, Any]] = []
    counts: Dict[Tuple[str, str], int] = {}
    for item in sorted(raw, key=lambda x: (x["rule"], x["lineno"], x["category"], x["detail"])):
        base_key = f"{item['category']}:{item['detail']}"
        count_key = (str(item["rule"]), base_key)
        ordinal = counts.get(count_key, 0) + 1
        counts[count_key] = ordinal
        key = base_key if ordinal == 1 else f"{base_key}#{ordinal}"
        entries.append(_build_entry(root, rel, item, key))
    return entries


def scan_project(root: Path) -> List[Dict[str, Any]]:
    root = Path(root)
    entries: List[Dict[str, Any]] = []
    for path in _iter_scan_files(root):
        entries.extend(scan_file(root, path))
    return sorted(entries, key=lambda e: (e["rule"], e["file"], e["key"]))


# ---------------------------------------------------------------------------
# 基线读写与比较
# ---------------------------------------------------------------------------

def _entry_id(entry: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (str(entry.get("rule")), str(entry.get("file")), str(entry.get("key")))


def _rule_counts(entries: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    counts = {rule: 0 for rule in sorted(RULE_DESCRIPTIONS)}
    for entry in entries:
        rule = str(entry.get("rule"))
        counts[rule] = counts.get(rule, 0) + 1
    return counts


def _validate_baseline(data: Mapping[str, Any]) -> None:
    if not isinstance(data, Mapping):
        raise ValueError("baseline root must be a JSON object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            "baseline schema_version mismatch: expected %r, got %r"
            % (SCHEMA_VERSION, data.get("schema_version"))
        )
    snapshot_date = data.get("snapshot_date")
    if not isinstance(snapshot_date, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", snapshot_date):
        raise ValueError("baseline snapshot_date must be YYYY-MM-DD")
    policy = data.get("policy")
    if not isinstance(policy, Mapping) or policy.get("only_decrease") is not True:
        raise ValueError("baseline policy.only_decrease must be true")
    rules = data.get("rules")
    if not isinstance(rules, Mapping):
        raise ValueError("baseline rules must be an object")
    for rule in sorted(RULE_DESCRIPTIONS):
        rule_meta = rules.get(rule)
        if not isinstance(rule_meta, Mapping):
            raise ValueError("baseline rules missing rule %s" % rule)
        if not isinstance(rule_meta.get("description"), str) or not rule_meta["description"].strip():
            raise ValueError("baseline rules.%s.description must be non-empty string" % rule)
        if not isinstance(rule_meta.get("count"), int) or rule_meta["count"] < 0:
            raise ValueError("baseline rules.%s.count must be non-negative int" % rule)
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("baseline entries must be a list")
    seen = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            raise ValueError("baseline entry #%d must be an object" % index)
        missing = [field for field in ENTRY_REQUIRED_FIELDS if field not in entry]
        if missing:
            raise ValueError(
                "baseline entry #%d missing fields: %s" % (index, ", ".join(missing))
            )
        for field in ("rule", "file", "key", "category", "reason", "owner", "removal_phase"):
            if not isinstance(entry.get(field), str) or not entry.get(field).strip():
                raise ValueError(
                    "baseline entry #%d field %s must be non-empty string" % (index, field)
                )
        if not isinstance(entry.get("line_at_snapshot"), int):
            raise ValueError(
                "baseline entry #%d line_at_snapshot must be int" % index
            )
        entry_id = _entry_id(entry)
        if entry_id in seen:
            raise ValueError("duplicate baseline entry: %r" % (entry_id,))
        seen.add(entry_id)
    actual_counts = _rule_counts(entries)
    for rule in sorted(RULE_DESCRIPTIONS):
        expected = rules[rule]["count"]
        if expected != actual_counts.get(rule, 0):
            raise ValueError(
                "baseline rules.%s.count=%d does not match entries=%d"
                % (rule, expected, actual_counts.get(rule, 0))
            )
    anchors = data.get("evidence_anchors")
    if not isinstance(anchors, list) or not anchors:
        raise ValueError("baseline evidence_anchors must be a non-empty list")
    for index, anchor in enumerate(anchors):
        if not isinstance(anchor, Mapping):
            raise ValueError("baseline evidence_anchors #%d must be an object" % index)
        for field in ("id", "anchor", "rule", "note"):
            if not isinstance(anchor.get(field), str) or not anchor[field].strip():
                raise ValueError(
                    "baseline evidence_anchors #%d field %s must be non-empty string"
                    % (index, field)
                )


def load_baseline(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise ValueError("baseline file not found: %s" % path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("failed to read baseline %s: %s" % (path, exc))
    _validate_baseline(data)
    return dict(data)


def _build_baseline_payload(
    current: Sequence[Mapping[str, Any]],
    existing: Optional[Mapping[str, Any]],
    snapshot_date: str,
) -> Dict[str, Any]:
    existing_map: Dict[Tuple[str, str, str], Mapping[str, Any]] = {}
    if existing:
        for entry in existing.get("entries", []):
            existing_map[_entry_id(entry)] = entry
    entries: List[Dict[str, Any]] = []
    for entry in sorted(current, key=lambda e: (e["rule"], e["file"], e["key"])):
        entry_id = _entry_id(entry)
        old = existing_map.get(entry_id)
        merged = dict(entry)
        if old:
            merged["reason"] = old.get("reason", merged["reason"])
            merged["owner"] = old.get("owner", merged["owner"])
            merged["removal_phase"] = old.get("removal_phase", merged["removal_phase"])
        entries.append(merged)
    counts = _rule_counts(entries)
    rules = {
        rule: {
            "description": RULE_DESCRIPTIONS[rule],
            "count": counts.get(rule, 0),
        }
        for rule in sorted(RULE_DESCRIPTIONS)
    }
    anchors = (
        list(existing.get("evidence_anchors", EVIDENCE_ANCHORS))
        if existing
        else [dict(anchor) for anchor in EVIDENCE_ANCHORS]
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot_date": snapshot_date,
        "policy": {
            "only_decrease": True,
            "match_by": "stable_key",
            "line_numbers": "informational_snapshot_only",
        },
        "rules": rules,
        "entries": entries,
        "evidence_anchors": anchors,
    }


def _dump_json(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def _format_entry_line(entry: Mapping[str, Any]) -> str:
    return (
        "{rule} {file}:{line} [{category}] {key} "
        "(owner={owner}, removal_phase={removal_phase})"
    ).format(
        rule=entry.get("rule"),
        file=entry.get("file"),
        line=entry.get("line_at_snapshot"),
        category=entry.get("category"),
        key=entry.get("key"),
        owner=entry.get("owner"),
        removal_phase=entry.get("removal_phase"),
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PG/SQLite SSOT 漂移扫描器（Phase 1.6 WP1）",
        epilog=(
            "红线:\n"
            "  - 基线只降不升；修复条目后必须用 --update-baseline --reason 降低基线\n"
            "  - 禁止手改 db_ssot_baseline.json、放宽白名单或抬高规则计数\n"
            "  - --allow-add 仅用于人工评审后的例外登记，默认拒绝放宽基线\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="只读检查当前代码与冻结基线是否一致（默认）",
    )
    mode.add_argument(
        "--update-baseline",
        action="store_true",
        help="按当前扫描结果更新基线（默认只允许缩减；需 --reason）",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="输出格式（默认 text）",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="基线文件路径（默认 docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json）",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="项目根目录（默认脚本上级目录；测试/工具可用）",
    )
    parser.add_argument(
        "--reason",
        default=None,
        help="--update-baseline 必填：本次基线变更原因（人工评审记录）",
    )
    parser.add_argument(
        "--allow-add",
        action="store_true",
        help="--update-baseline 时显式允许新增基线条目（需人工评审，默认拒绝）",
    )
    parser.add_argument(
        "--snapshot-date",
        default=None,
        help="--update-baseline 可选：覆盖 snapshot_date（默认保留既有或 2026-12-28）",
    )
    return parser.parse_args(argv)


def _resolve_paths(args: argparse.Namespace) -> Tuple[Path, Path]:
    root = Path(args.root).resolve() if args.root else PROJECT_ROOT
    if args.baseline:
        baseline = Path(args.baseline).resolve()
    else:
        baseline = root / DEFAULT_BASELINE_REL
    return root, baseline


def _cmd_check(root: Path, baseline_path: Path, output_format: str) -> int:
    try:
        baseline = load_baseline(baseline_path)
    except ValueError as exc:
        print("[ERROR] %s" % exc, file=sys.stderr)
        return 2

    current = scan_project(root)
    unlisted_modules = scan_unlisted_backend_modules(root)
    baseline_entries = list(baseline.get("entries", []))
    baseline_keys = {_entry_id(e) for e in baseline_entries}
    current_keys = {_entry_id(e) for e in current}
    new_keys = sorted(current_keys - baseline_keys)
    stale_keys = sorted(baseline_keys - current_keys)
    current_map = {_entry_id(e): e for e in current}
    baseline_map = {_entry_id(e): e for e in baseline_entries}
    current_counts = _rule_counts(current)
    baseline_counts = _rule_counts(baseline_entries)
    has_drift = bool(new_keys or stale_keys or unlisted_modules)

    if output_format == "json":
        payload = {
            "status": "drift" if has_drift else "ok",
            "baseline": str(baseline_path),
            "root": str(root),
            "current_count": len(current),
            "baseline_count": len(baseline_entries),
            "current_rule_counts": current_counts,
            "baseline_rule_counts": baseline_counts,
            "new_violations": [
                {
                    "rule": key[0],
                    "file": key[1],
                    "key": key[2],
                    "entry": current_map[key],
                }
                for key in new_keys
            ],
            "stale_baseline_entries": [
                {
                    "rule": key[0],
                    "file": key[1],
                    "key": key[2],
                    "entry": baseline_map[key],
                }
                for key in stale_keys
            ],
            "unlisted_backend_modules": unlisted_modules,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            "[SSOT] current=%d baseline=%d new=%d stale=%d unlisted_backend_modules=%d"
            % (
                len(current),
                len(baseline_entries),
                len(new_keys),
                len(stale_keys),
                len(unlisted_modules),
            )
        )
        for rule in sorted(RULE_DESCRIPTIONS):
            print(
                "  %s current=%d baseline=%d"
                % (rule, current_counts.get(rule, 0), baseline_counts.get(rule, 0))
            )
        if new_keys:
            print("[SSOT] new violations (not in baseline):")
            for key in new_keys:
                print("  " + _format_entry_line(current_map[key]))
        if stale_keys:
            print("[SSOT] stale baseline entries (fixed; remove via --update-baseline --reason):")
            for key in stale_keys:
                print("  " + _format_entry_line(baseline_map[key]))
        if unlisted_modules:
            print(
                "[SSOT] unlisted backend-specific modules (register in %s):"
                % ALLOWLIST_CONST_NAME
            )
            for item in unlisted_modules:
                print("  %s (%s)" % (item["module"], item["file"]))

    return 1 if has_drift else 0


def _cmd_update_baseline(
    root: Path,
    baseline_path: Path,
    reason: Optional[str],
    allow_add: bool,
    snapshot_date: Optional[str],
) -> int:
    if not reason or not reason.strip():
        print(
            "[ERROR] --update-baseline requires non-empty --reason",
            file=sys.stderr,
        )
        return 2

    existing: Optional[Dict[str, Any]] = None
    if baseline_path.exists():
        try:
            existing = load_baseline(baseline_path)
        except ValueError as exc:
            print("[ERROR] %s" % exc, file=sys.stderr)
            return 2

    current = scan_project(root)
    current_keys = {_entry_id(e) for e in current}
    existing_keys = {_entry_id(e) for e in existing.get("entries", [])} if existing else set()
    added = sorted(current_keys - existing_keys)
    removed = sorted(existing_keys - current_keys)

    if existing is not None and added and not allow_add:
        print(
            "[ERROR] refusing to widen baseline: %d new entries require --allow-add "
            "and human review" % len(added),
            file=sys.stderr,
        )
        for key in added:
            entry = next(e for e in current if _entry_id(e) == key)
            print("  " + _format_entry_line(entry), file=sys.stderr)
        return 1

    if snapshot_date is None:
        snapshot_date = (
            str(existing.get("snapshot_date")) if existing else SNAPSHOT_DATE
        )
    payload = _build_baseline_payload(current, existing, snapshot_date)
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(_dump_json(payload), encoding="utf-8")
    print(
        "[SSOT] baseline updated: %s (entries=%d, added=%d, removed=%d, reason=%s)"
        % (baseline_path, len(current), len(added), len(removed), reason.strip())
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    root, baseline_path = _resolve_paths(args)
    if not root.is_dir():
        print("[ERROR] project root not found: %s" % root, file=sys.stderr)
        return 2
    if args.update_baseline:
        return _cmd_update_baseline(
            root,
            baseline_path,
            reason=args.reason,
            allow_add=args.allow_add,
            snapshot_date=args.snapshot_date,
        )
    return _cmd_check(root, baseline_path, args.format)


if __name__ == "__main__":
    sys.exit(main())
