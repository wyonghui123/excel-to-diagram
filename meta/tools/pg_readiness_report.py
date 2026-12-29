#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PostgreSQL + RLS 迁移准备度清点（Phase 0）

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §4 Phase 0

只读扫描，不改代码/DB/服务：
- 租户表分类计数（真源 meta/core/tenancy.py）
- raw SQL 分布（消费既有护栏账本 tenant_raw_sql_baseline.json / tenant_raw_sql_files.json）
- system_scope / current_tenant_id 调用点
- sqlite3.connect 直连文件
- SQLite 专有语法分布（AST 字符串常量：PRAGMA / sqlite_master / INSERT OR REPLACE /
  AUTOINCREMENT / datetime('now') / ? 占位符）
- 非 DB 旁路候选清单（文件读写 / 上传下载 / 临时文件 / 缓存 / 搜索 / 队列 / 文件日志）
- 四道护栏与运行时统计基线（get_fallback_stats / get_rewrite_stats / scope 指纹比对）

用法:
  python meta/tools/pg_readiness_report.py [--out PATH]
  python meta/tools/pg_readiness_report.py --check [--baseline PATH]

退出码:
  0 成功 / --check 通过
  1 --check 发现冻结指标超过基线
  2 参数或基线文件错误
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core import tenancy  # noqa: E402

SPEC_DIR = PROJECT_ROOT / "docs" / "specs" / "spec-tenant-pg-rls-2026-12-16"
DEFAULT_OUT = SPEC_DIR / "baseline-phase0.json"
TENANT_TEST_DIR = PROJECT_ROOT / "meta" / "tests" / "service" / "tenant"
RAW_SQL_LEDGER = TENANT_TEST_DIR / "tenant_raw_sql_baseline.json"
RAW_SQL_FILES = TENANT_TEST_DIR / "tenant_raw_sql_files.json"
BLINDSPOT_BASELINE = TENANT_TEST_DIR / "tenant_blindspot_baseline.json"
SELF_REL = "meta/tools/pg_readiness_report.py"
# 契约注册表：只声明方言元数据与模式清单（AUTOINCREMENT/PRAGMA/sqlite_master/
# datetime('now') 等字面量用于驱动适配器与迁移兼容检查），不含可执行 SQL，
# 不纳入 SQLite 专有写法清点（spec §3.11 R7）。
CONTRACT_REGISTRY_RELS = frozenset({
    "meta/core/db_backends.py",
    "meta/core/backend_contracts.py",
    "meta/core/backend_test_registry.py",
    "meta/core/backend_profiles/pg.py",
    "meta/core/backend_profiles/sqlite.py",
})

SQLITE_PATTERNS: Dict[str, str] = {
    "PRAGMA": r"\bPRAGMA\b",
    "sqlite_master": r"\b(?:sqlite_master|sqlite_temp_master|sqlite_sequence)\b",
    "INSERT OR REPLACE": r"\bINSERT\s+OR\s+REPLACE\b",
    "AUTOINCREMENT": r"\bAUTOINCREMENT\b",
    "datetime_now": r"datetime\s*\(\s*['\"]now['\"]\s*\)",
}

BYPASS_PATTERNS: Dict[str, str] = {
    "file_write": r"\bopen\s*\([^)\n]*['\"][wax][b+]?['\"]|\.write_text\s*\(|\.write_bytes\s*\(",
    "upload_download": r"\brequest\.files\b|\bsend_file\s*\(|\bsend_from_directory\s*\(",
    "tempfile": r"\btempfile\b",
    "queue_async": r"\bThreadPoolExecutor\b|\bProcessPoolExecutor\b|\bqueue\.\w+",
    "file_logging": r"\bFileHandler\b",
}

GUARD_TESTS = (
    "meta/tests/service/tenant/test_tenant_paths_all.py",
    "meta/tests/service/tenant/test_tenant_blindspots.py",
    "meta/tests/service/tenant/test_tenant_core_all.py",
    "meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py",
    "meta/tests/service/tenant/test_tenant_isolation.py",
)

# 非 DB 旁路只统计运行时模块；工具/脚本/迁移/开发脚本不属于运行时旁路
BYPASS_SCAN_EXCLUDES = (
    "meta/tools/",
    "meta/scripts/",
    "meta/dev/",
    "meta/migrations/",
)

_DOCSTRING_HOLDERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
_TEST_DEF_RE = re.compile(r"^def\s+test_", re.MULTILINE)
_TOP_FILES = 15


def _tracked_py_files(rel_scope: str = "meta") -> List[Path]:
    """优先取 git 跟踪的 meta/**.py（与护栏同口径，排除未跟踪 WIP）。"""
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z", "--", rel_scope],
            cwd=str(PROJECT_ROOT), capture_output=True, check=True, timeout=60,
        )
        rels = [p for p in proc.stdout.decode("utf-8", "replace").split("\0")
                if p.endswith(".py")]
        if rels:
            return [PROJECT_ROOT / p for p in rels]
    except Exception:  # noqa: BLE001 - 非 git 仓库退化为磁盘扫描
        pass
    return sorted((PROJECT_ROOT / rel_scope).rglob("*.py"))


def _production_files() -> List[Path]:
    files = []
    for path in _tracked_py_files("meta"):
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        if rel.startswith("meta/tests/") or rel == SELF_REL or rel in CONTRACT_REGISTRY_RELS:
            continue
        if not path.is_file():
            continue
        files.append(path)
    return sorted(files)


def _parse(path: Path):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _docstring_ids(tree: ast.AST):
    ids = set()
    for node in ast.walk(tree):
        if not isinstance(node, _DOCSTRING_HOLDERS):
            continue
        body = getattr(node, "body", [])
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            ids.add(id(body[0].value))
    return ids


def _scope_fingerprint() -> str:
    names = "\n".join(sorted(tenancy.TENANT_SCOPED_TABLES))
    return hashlib.sha256(names.encode("utf-8")).hexdigest()


def _yaml_tenancy_reason(table: str) -> str:
    yaml_path = PROJECT_ROOT / "meta" / "schemas" / f"{table}.yaml"
    try:
        for line in yaml_path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("tenancy_reason:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def _scan_tenant_tables() -> Dict[str, Any]:
    exempt_details = [
        {"table": table, "reason": _yaml_tenancy_reason(table)}
        for table in sorted(tenancy.EXEMPT_TABLES)
    ]
    return {
        "tenant_scoped": len(tenancy.TENANT_SCOPED_TABLES),
        "platform": len(tenancy.PLATFORM_TABLES),
        "exempt": len(tenancy.EXEMPT_TABLES),
        "exempt_tables": sorted(tenancy.EXEMPT_TABLES),
        "exempt_details": exempt_details,
        "platform_views": len(tenancy.PLATFORM_VIEWS),
        "schema_shared": len(tenancy.SCHEMA_SHARED_TABLES),
        "schema_shared_tables": sorted(tenancy.SCHEMA_SHARED_TABLES),
        "all_tables": len(tenancy.ALL_TABLES),
        "scope_fingerprint": _scope_fingerprint(),
        "note": "真源 meta/core/tenancy.py；未分类表由 "
                "meta/tests/service/tenant/test_tenant_core_all.py::test_every_table_is_classified 拦截",
    }


def _latest_ledger_entry(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not entries:
        return {}
    last = entries[-1]
    return {key: last.get(key) for key in ("date", "literal", "dynamic", "write")}


def _scan_raw_sql_guard(tenant_fp: str) -> Dict[str, Any]:
    """消费既有护栏账本，不重复实现 raw SQL 扫描器。"""
    out: Dict[str, Any] = {
        "ledger_path": RAW_SQL_LEDGER.relative_to(PROJECT_ROOT).as_posix(),
        "files_snapshot_path": RAW_SQL_FILES.relative_to(PROJECT_ROOT).as_posix(),
    }
    try:
        ledger = json.loads(RAW_SQL_LEDGER.read_text(encoding="utf-8"))
        out["latest"] = {key: _latest_ledger_entry(value)
                         for key, value in (ledger.get("series") or {}).items()}
        out["ledger_fingerprint"] = ledger.get("tenant_scope_fingerprint")
        out["fingerprint_matches_current"] = (
            ledger.get("tenant_scope_fingerprint") == tenant_fp
        )
    except (OSError, ValueError) as exc:
        out["ledger_error"] = str(exc)

    try:
        snapshot = json.loads(RAW_SQL_FILES.read_text(encoding="utf-8"))
        files = snapshot.get("files") or {}
        sums = {key: 0 for key in ("literal", "dynamic", "write")}
        for counts in files.values():
            for key in sums:
                sums[key] += int(counts.get(key) or 0)
        out["files_snapshot"] = {
            "files_with_findings": len(files),
            "totals": sums,
        }
    except (OSError, ValueError) as exc:
        out["files_snapshot_error"] = str(exc)
    return out


def _scan_code(files: List[Path]) -> Tuple[Dict[str, Any], List[str]]:
    sqlite_res = {name: re.compile(rx, re.IGNORECASE)
                  for name, rx in SQLITE_PATTERNS.items()}
    placeholder_sql = re.compile(
        r"\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|PRAGMA)\b", re.IGNORECASE)
    bypass_res = {name: re.compile(rx, re.IGNORECASE)
                  for name, rx in BYPASS_PATTERNS.items()}

    syntax_files: Dict[str, Dict[str, int]] = {
        name: {} for name in list(SQLITE_PATTERNS) + ["question_mark_placeholder"]
    }
    system_scope_files: Dict[str, int] = {}
    current_tenant_files: Dict[str, int] = {}
    sqlite3_connect_files: Dict[str, int] = {}
    sqlite3_connection_files: Dict[str, int] = {}
    bypass_files: Dict[str, Dict[str, int]] = {name: {} for name in BYPASS_PATTERNS}
    cache_modules: List[str] = []
    search_modules: List[str] = []
    scan_errors: List[str] = []

    for path in files:
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        tree = _parse(path)
        if tree is None:
            scan_errors.append(rel)
            continue

        low_name = path.name.lower()
        if not rel.startswith(BYPASS_SCAN_EXCLUDES):
            if "cache" in low_name:
                cache_modules.append(rel)
            if "search" in low_name:
                search_modules.append(rel)

        doc_ids = _docstring_ids(tree)
        sqlite_alias = set()
        sqlite_connect_alias = set()
        sqlite_connection_alias = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sqlite3":
                        sqlite_alias.add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
                for alias in node.names:
                    target = alias.asname or alias.name
                    if alias.name == "connect":
                        sqlite_connect_alias.add(target)
                    elif alias.name == "Connection":
                        sqlite_connection_alias.add(target)

        counts: Dict[str, int] = {name: 0 for name in syntax_files}
        ss_calls = 0
        ct_calls = 0
        connect_calls = 0
        connection_calls = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in doc_ids:
                    continue
                text = node.value
                for name, rx in sqlite_res.items():
                    found = sum(1 for _ in rx.finditer(text))
                    if found:
                        counts[name] += found
                if "?" in text and placeholder_sql.search(text):
                    counts["question_mark_placeholder"] += text.count("?")
            elif isinstance(node, ast.Call):
                func = node.func
                fname = None
                if isinstance(func, ast.Name):
                    fname = func.id
                elif isinstance(func, ast.Attribute):
                    fname = func.attr
                if fname == "system_scope":
                    ss_calls += 1
                elif fname == "current_tenant_id":
                    ct_calls += 1
                if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                    if func.value.id in sqlite_alias:
                        if func.attr == "connect":
                            connect_calls += 1
                        elif func.attr == "Connection":
                            connection_calls += 1
                elif isinstance(func, ast.Name):
                    if func.id in sqlite_connect_alias:
                        connect_calls += 1
                    elif func.id in sqlite_connection_alias:
                        connection_calls += 1

        for name, count in counts.items():
            if count:
                syntax_files[name][rel] = count
        if ss_calls:
            system_scope_files[rel] = ss_calls
        if ct_calls:
            current_tenant_files[rel] = ct_calls
        if connect_calls:
            sqlite3_connect_files[rel] = connect_calls
        if connection_calls:
            sqlite3_connection_files[rel] = connection_calls

        if rel.startswith(BYPASS_SCAN_EXCLUDES):
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for name, rx in bypass_res.items():
            found = len(rx.findall(source))
            if found:
                bypass_files[name][rel] = found

    def _top(mapping: Dict[str, int], limit: int = _TOP_FILES):
        items = sorted(mapping.items(), key=lambda kv: (-kv[1], kv[0]))
        return [[rel, count] for rel, count in items[:limit]]

    syntax_out = {}
    for name, mapping in syntax_files.items():
        syntax_out[name] = {
            "occurrences": sum(mapping.values()),
            "files_count": len(mapping),
            "top_files": _top(mapping),
        }

    def _call_block(mapping: Dict[str, int]) -> Dict[str, Any]:
        return {
            "total": sum(mapping.values()),
            "files_count": len(mapping),
            "files": dict(sorted(mapping.items())),
        }

    metrics = {
        "system_scope_calls": _call_block(system_scope_files),
        "current_tenant_id_calls": _call_block(current_tenant_files),
        "sqlite3_connect": {
            "calls": sum(sqlite3_connect_files.values()),
            "files_count": len(sqlite3_connect_files),
            "files": dict(sorted(sqlite3_connect_files.items())),
            "connection_alias_calls": sum(sqlite3_connection_files.values()),
            "connection_alias_files": dict(sorted(sqlite3_connection_files.items())),
        },
        "sqlite_syntax": {
            "patterns": syntax_out,
            "note": "扫描 meta/（git tracked 生产文件，剔除 meta/tests）AST 字符串常量；排除 docstring",
        },
    }
    bypass = {
        "note": "运行时候选文件清单（静态匹配，已剔除 tools/scripts/dev/migrations），"
                "需人工确认归属与承接方式（spec §3.7）",
    }
    for name, mapping in bypass_files.items():
        bypass[name] = {
            "matches": sum(mapping.values()),
            "files_count": len(mapping),
            "files": _top(mapping, limit=50),
        }
    bypass["cache_modules"] = {"files_count": len(cache_modules),
                               "files": cache_modules[:50]}
    bypass["search_modules"] = {"files_count": len(search_modules),
                                "files": search_modules[:50]}
    return {"metrics": metrics, "non_db_bypass_candidates": bypass}, scan_errors


def _runtime_stats() -> Dict[str, Any]:
    from meta.core.backend_contracts import (
        ENV_TENANT_REQUIRE_CONTEXT,
        ENV_TENANT_SQL_REWRITE,
    )
    out: Dict[str, Any] = {
        "env": {
            ENV_TENANT_REQUIRE_CONTEXT: None,
            ENV_TENANT_SQL_REWRITE: None,
            "TENANT_ENFORCE_ENABLED": None,
        },
        "note": "进程内计数器快照；本脚本不执行业务流量，通常为 0",
    }
    for key in out["env"]:
        out["env"][key] = os.environ.get(key)
    try:
        from meta.core import tenant_context
        out["get_fallback_stats"] = tenant_context.get_fallback_stats()
    except Exception as exc:  # noqa: BLE001
        out["get_fallback_stats_error"] = str(exc)
    try:
        from meta.core import tenant_sql_rewriter
        out["get_rewrite_stats"] = tenant_sql_rewriter.get_rewrite_stats()
    except Exception as exc:  # noqa: BLE001
        out["get_rewrite_stats_error"] = str(exc)
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _guardrails() -> Dict[str, Any]:
    tests = {}
    for rel in GUARD_TESTS:
        path = PROJECT_ROOT / rel
        entry: Dict[str, Any] = {"exists": path.is_file()}
        if path.is_file():
            entry["test_defs"] = len(
                _TEST_DEF_RE.findall(path.read_text(encoding="utf-8", errors="ignore")))
            entry["sha256"] = _sha256(path)
        tests[rel] = entry

    baselines = {}
    for label, path in (
        ("raw_sql_ledger", RAW_SQL_LEDGER),
        ("raw_sql_files", RAW_SQL_FILES),
        ("blindspot", BLINDSPOT_BASELINE),
    ):
        if not path.is_file():
            baselines[label] = {"exists": False}
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        baselines[label] = {
            "exists": True,
            "sha256": _sha256(path),
        }
        if label == "blindspot":
            baselines[label]["native_sqlite_files"] = len(
                data.get("native_sqlite_files") or [])
            baselines[label]["files_with_findings"] = len(data.get("files") or {})
    return {"tests": tests, "baselines": baselines, "note": "静态快照；未执行测试"}


def _scan_migration_policy() -> Dict[str, Any]:
    """迁移版本唯一性与 PG 覆盖口径（spec-rule-model-evolution §15.13 / M9-0c）。"""
    try:
        from meta.core import migration_policy as policy

        directory = PROJECT_ROOT / "meta" / "migrations"
        duplicates = policy.duplicate_version_report(directory)
        pg_compat = policy.pg_compatibility_report(directory)
        return {
            "duplicates_ok": duplicates["ok"],
            "new_duplicate_versions": duplicates["violations"],
            "pg_ok": pg_compat["ok"],
            "pg_errors": pg_compat["errors"],
            "pg_warnings": pg_compat["warnings"],
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def build_report() -> Dict[str, Any]:
    files = _production_files()
    code, scan_errors = _scan_code(files)
    tables = _scan_tenant_tables()
    report = {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "spec": "docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md",
        "scope": {
            "production_files_scanned": len(files),
            "scan_errors": scan_errors,
        },
        "tenant_tables": tables,
        "raw_sql_guard": _scan_raw_sql_guard(tables["scope_fingerprint"]),
        "runtime": _runtime_stats(),
        "metrics": code["metrics"],
        "non_db_bypass_candidates": code["non_db_bypass_candidates"],
        "guardrails": _guardrails(),
        "migration_policy": _scan_migration_policy(),
    }
    return report


def frozen_values(report: Dict[str, Any]) -> Dict[str, int]:
    """冻结指标：新代码不得新增 SQLite 专有语法与 sqlite3 直连。"""
    metrics = report["metrics"]
    values: Dict[str, int] = {
        "sqlite3_connect.calls": metrics["sqlite3_connect"]["calls"],
        "sqlite3_connect.files_count": metrics["sqlite3_connect"]["files_count"],
    }
    for name, block in metrics["sqlite_syntax"]["patterns"].items():
        values[f"sqlite_syntax.{name}.occurrences"] = block["occurrences"]
    return values


def _check(baseline_path: Path) -> int:
    if not baseline_path.is_file():
        print(f"[FAIL] 基线不存在: {baseline_path}")
        return 2
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    current = build_report()
    base_vals = frozen_values(baseline)
    cur_vals = frozen_values(current)
    regressions = []
    for key in sorted(set(base_vals) | set(cur_vals)):
        old = int(base_vals.get(key, 0))
        new = int(cur_vals.get(key, 0))
        if new > old:
            regressions.append((key, old, new))
    if regressions:
        print("[FAIL] 冻结规则被破坏（SQLite 专有语法 / sqlite3 直连只能降不能升）：")
        for key, old, new in regressions:
            print(f"  - {key}: 基线 {old} -> 当前 {new}")
        print(f"  基线: {baseline_path}")
        return 1
    print(f"[OK] 冻结指标未上升（对比基线 {baseline_path.name}）")
    return 0


def _print_summary(report: Dict[str, Any]) -> None:
    tables = report["tenant_tables"]
    print(f"[OK] 扫描生产文件 {report['scope']['production_files_scanned']} 个"
          f"（解析失败 {len(report['scope']['scan_errors'])}）")
    print(f"[tenant] 租户表 {tables['tenant_scoped']} / 平台表 {tables['platform']}"
          f" / 豁免 {tables['exempt']}；指纹 {tables['scope_fingerprint'][:12]}…")
    raw = report["raw_sql_guard"]
    if "latest" in raw:
        for scope, item in raw["latest"].items():
            print(f"[raw_sql:{scope}] {item}")
        print(f"[raw_sql] 指纹一致: {raw.get('fingerprint_matches_current')}")
    m = report["metrics"]
    print(f"[system_scope] 调用 {m['system_scope_calls']['total']} 处"
          f" / {m['system_scope_calls']['files_count']} 文件")
    print(f"[current_tenant_id] 调用 {m['current_tenant_id_calls']['total']} 处"
          f" / {m['current_tenant_id_calls']['files_count']} 文件")
    print(f"[sqlite3.connect] {m['sqlite3_connect']['calls']} 处"
          f" / {m['sqlite3_connect']['files_count']} 文件")
    for name, block in m["sqlite_syntax"]["patterns"].items():
        print(f"[sqlite syntax] {name}: {block['occurrences']} 处"
              f" / {block['files_count']} 文件")
    for name, block in report["non_db_bypass_candidates"].items():
        if isinstance(block, dict) and "files_count" in block:
            print(f"[bypass] {name}: {block['files_count']} 文件")
    mp = report.get("migration_policy") or {}
    if "error" in mp:
        print(f"[migration_policy] 检查失败: {mp['error']}")
    elif mp:
        print(f"[migration_policy] 版本唯一={mp['duplicates_ok']} "
              f"PG 覆盖={mp['pg_ok']} 待后续回填={len(mp['pg_warnings'])}")


def main() -> int:
    parser = argparse.ArgumentParser(description="PG + RLS 迁移准备度清点（Phase 0）")
    parser.add_argument("--out", default=str(DEFAULT_OUT),
                        help="基线 JSON 输出路径（默认 docs/specs/.../baseline-phase0.json）")
    parser.add_argument("--baseline", default=None,
                        help="--check 对比的基线路径（默认同 --out）")
    parser.add_argument("--check", action="store_true",
                        help="只校验冻结指标不上升，不写文件")
    args = parser.parse_args()

    if args.check:
        baseline = Path(args.baseline or args.out)
        if not baseline.is_absolute():
            baseline = PROJECT_ROOT / baseline
        return _check(baseline)

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    report = build_report()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    _print_summary(report)
    print(f"[OK] 已写入 {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
