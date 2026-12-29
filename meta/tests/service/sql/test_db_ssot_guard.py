# -*- coding: utf-8 -*-
"""PG/SQLite SSOT 漂移守卫测试（Phase 1.6 WP1.3 / WP1.4）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP1

验证:
- 基线 schema / 字段完整，计数与扫描结果一致；
- 当前扫描集合等于冻结基线（只降不升，且不允许僵尸条目）；
- 扫描器对 R1-R7 注入违规必失败，provider/profile 白名单生效；
- 稳定 key 在行号漂移时保持不变；
- CLI 退出码 0/1/2、--update-baseline 必须带 --reason、拒绝无 --allow-add 放宽基线；
- 扫描输出确定性（同输入两次字节一致）。
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
SCANNER_PATH = REPO_ROOT / "scripts" / "check_db_ssot.py"
BASELINE_PATH = (
    REPO_ROOT
    / "docs"
    / "specs"
    / "spec-tenant-pg-rls-2026-12-16"
    / "db_ssot_baseline.json"
)

_spec = importlib.util.spec_from_file_location("check_db_ssot", SCANNER_PATH)
ssot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ssot)


def _entry_id(entry):
    return (entry["rule"], entry["file"], entry["key"])


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, str(SCANNER_PATH), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _write_json(path: Path, payload) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _empty_baseline_payload():
    return {
        "schema_version": ssot.SCHEMA_VERSION,
        "snapshot_date": "2026-12-28",
        "policy": {
            "only_decrease": True,
            "match_by": "stable_key",
            "line_numbers": "informational_snapshot_only",
        },
        "rules": {
            rule: {
                "description": ssot.RULE_DESCRIPTIONS[rule],
                "count": 0,
            }
            for rule in sorted(ssot.RULE_DESCRIPTIONS)
        },
        "entries": [],
        "evidence_anchors": [dict(anchor) for anchor in ssot.EVIDENCE_ANCHORS],
    }


def _rules_for(rel: str, source: str):
    return {item["rule"] for item in ssot.scan_source(rel, source)}


@pytest.fixture(scope="module")
def repo_check_json():
    """整个模块只对真实仓库执行一次 CLI 全量扫描（扫描约 25-30s）。"""
    result = _run_cli("--check", "--format", "json")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# --------------------------------------------------------------------------
# 基线 schema / 当前扫描一致性
# --------------------------------------------------------------------------

def test_baseline_schema_and_required_metadata():
    data = ssot.load_baseline(BASELINE_PATH)
    assert data["schema_version"] == ssot.SCHEMA_VERSION == 1
    assert data["snapshot_date"] == "2026-12-28"
    assert data["policy"]["only_decrease"] is True
    assert set(data["rules"]) == set(ssot.RULE_DESCRIPTIONS)
    for rule, meta in data["rules"].items():
        assert meta["description"] == ssot.RULE_DESCRIPTIONS[rule]
        assert isinstance(meta["count"], int)

    anchors = data["evidence_anchors"]
    assert [anchor["id"] for anchor in anchors] == ["S%d" % i for i in range(1, 11)]
    for anchor in anchors:
        anchor_path = anchor["anchor"].split(":", 1)[0]
        assert (REPO_ROOT / anchor_path).exists(), anchor["anchor"]

    assert data["entries"], "SSOT 基线不能为空"
    for entry in data["entries"]:
        for field in ssot.ENTRY_REQUIRED_FIELDS:
            assert field in entry, entry
        for field in ("rule", "file", "key", "category", "reason", "owner", "removal_phase"):
            assert isinstance(entry[field], str) and entry[field].strip(), entry
        assert entry["rule"] in ssot.RULE_DESCRIPTIONS
        assert isinstance(entry["line_at_snapshot"], int)
        assert entry["line_at_snapshot"] > 0
        assert (REPO_ROOT / entry["file"]).is_file(), entry["file"]


def test_baseline_entries_cover_s1_s10_evidence_points():
    data = ssot.load_baseline(BASELINE_PATH)
    entries = data["entries"]

    def has(rule, file_part, key_part=""):
        return any(
            e["rule"] == rule
            and file_part in e["file"]
            and key_part in e["key"]
            for e in entries
        )

    # WP5.1 后 schema_generator authoring 路径不再直连 pg_rls
    assert not has("R1", "meta/core/schema_generator.py", "meta.core.pg_rls")
    assert not has("R1", "meta/core/sql_adapters.py", "meta.core.pg_rls")
    # WP3.1 后 datasource 运行时工厂经 override hook / adapter 注册表，不再直连测试包
    assert not has("R2", "meta/core/datasource.py", "meta.tests")
    # WP7.1 后 app_builder 经 runtime provider 分派，不再做后端相等比较
    assert not has("R3", "meta/core/app_builder.py")
    assert not has("R3", "meta/core/db_health_monitor.py")
    assert not has("R3", "meta/core/datasource.py")
    # WP5.1 后 schema_generator 经 SchemaDDLProvider 分派，不再做后端相等比较
    assert not has("R3", "meta/core/schema_generator.py")
    # WP6.1/WP6.3 后 migration_runner 经 MigrationProvider 解析后端，不再做后端相等比较
    assert not has("R3", "meta/core/migration_runner.py")
    assert not has("R1", "meta/core/migration_runner.py")
    # WP2.5 后迁移基线路径/生成物名由 PG profile 注入，不再硬编码 generated_rls.sql
    assert not has("R4", "meta/core/migration_runner.py", "generated_rls.sql")
    assert not has("R4", "meta/core/pg_ops.py", "generated_rls.sql")
    # WP5.4 后 schema 快照路径/名称由 backend profile 提供，不再硬编码快照文件名
    assert not has("R4", "meta/tools/sync_schema.py", "generated_schema")
    assert not has("R5", "meta/core/sql_adapters.py", "PG_DSN")
    # WP8.1 后 db_path 从 sqlite profile env_constants 派生，不再硬编码 env 名
    assert not has("R5", "meta/core/db_path.py")
    assert not has("R6", "meta/core/sql_adapters.py", "PGBOUNCER_FORBIDDEN_SQL_PATTERNS")
    # WP3.2 后测试命名空间 env 由测试入口/provider 读取，运行时核心不再直读
    assert not has("R7", "meta/core/datasource.py", "TEST_DB_BACKEND")
    assert not has("R7", "meta/server.py", "TEST_DB_BACKEND")
    # WP2 后 db_backends 门面不再承载 PG 专有 import/env/regex（仅由 profile/provider 承载）
    assert not has("R1", "meta/core/db_backends.py")
    assert not has("R5", "meta/core/db_backends.py")
    assert not has("R6", "meta/core/db_backends.py")


def test_compat_aliases_registered_with_removal_phase_and_work():
    from meta.core import backend_contracts as contracts
    from meta.core import db_backends as legacy
    from meta.core import pg_rls

    assert contracts.COMPAT_ALIASES
    contracts.validate_compat_aliases()
    aliases = {}
    for entry in contracts.COMPAT_ALIASES:
        for field in ("alias", "target", "kind", "reason", "owner", "removal_phase"):
            assert isinstance(entry.get(field), str) and entry[field].strip(), entry
        assert entry["removal_phase"].startswith("Phase "), entry
        assert entry["alias"] not in aliases, entry["alias"]
        aliases[entry["alias"]] = entry["removal_phase"]

    assert aliases["meta.core.db_backends"] == "Phase 5"
    assert aliases["meta.core.pg_rls.PG_PROFILE_DEFAULTS"] == "Phase 4"
    assert aliases["meta.core.db_backends.ENV_*"] == "Phase 5"

    # 旧导入路径仍可用且与真源同源
    from meta.core.db_backends import (  # noqa: F401
        ENV_RUNTIME_PG_DSN,
        ENV_TEST_PG_DSN,
        MIN_PG_VERSION,
        ROLE_APP,
        ROLE_MIGRATOR,
        ROLE_OPS,
        _mask_dsn,
        pg_profile_defaults,
    )
    from meta.core.db_backends import SQLITE_ONLY_TESTS  # noqa: F401

    assert ENV_RUNTIME_PG_DSN == "PG_DSN"
    assert ENV_TEST_PG_DSN == "PG_TEST_DSN"
    assert MIN_PG_VERSION == pg_rls.MIN_PG_VERSION
    assert ROLE_APP == pg_rls.ROLE_APP
    assert ROLE_MIGRATOR == pg_rls.ROLE_MIGRATOR
    assert ROLE_OPS == pg_rls.ROLE_OPS
    assert _mask_dsn("postgresql://u:p@h:5432/db").endswith("/db")
    assert ":***@" in _mask_dsn("postgresql://u:p@h:5432/db")
    assert pg_profile_defaults() == dict(
        legacy.BACKEND_PROFILES[legacy.BACKEND_PG].env_defaults
    )
    assert pg_rls.PG_PROFILE_DEFAULTS == pg_profile_defaults()
    assert "PG_PROFILE_DEFAULTS" not in vars(pg_rls)


def test_current_scan_matches_baseline_only_decrease(repo_check_json):
    baseline = ssot.load_baseline(BASELINE_PATH)
    payload = repo_check_json

    assert payload["status"] == "ok"
    assert payload["new_violations"] == []
    assert payload["stale_baseline_entries"] == []
    assert payload["current_count"] == payload["baseline_count"]
    assert payload["current_rule_counts"] == payload["baseline_rule_counts"]

    current_counts = payload["current_rule_counts"]
    for rule, meta in baseline["rules"].items():
        assert meta["count"] == current_counts[rule], rule


def test_resolvers_do_not_import_meta_tests():
    from meta.core import db_backends as db

    for func in (db.resolve_runtime_backend, db.resolve_test_backend):
        source = inspect.getsource(func)
        assert "meta.tests" not in source
        assert "test_db_support" not in source


# --------------------------------------------------------------------------
# 规则注入：白名单外必失败
# --------------------------------------------------------------------------

def test_r1_r2_r3_r4_r5_r7_injected_violations_detected():
    fake = "meta/core/new_ssot_fake.py"

    assert "R1" in _rules_for(fake, "from meta.core.pg_rls import GUC_TENANT_ID\n")
    assert "R1" in _rules_for(fake, "import meta.core.pg_ops\n")
    assert "R2" in _rules_for(fake, "from meta.tests import test_db_support\n")
    assert "R3" in _rules_for(fake, "if backend == 'pg':\n    pass\n")
    assert "R3" in _rules_for(fake, "if backend != BACKEND_SQLITE:\n    pass\n")
    assert "R3" in _rules_for(fake, "if dialect == 'postgresql':\n    pass\n")
    assert "R3" in _rules_for(fake, "if _is_pg:\n    pass\n")
    assert "R4" in _rules_for(fake, "SNAP = 'meta/schemas/generated_schema_pg.sql'\n")
    assert "R5" in _rules_for(fake, "DSN = os.environ.get('PG_DSN')\n")
    assert "R5" in _rules_for(fake, "KEY = 'TENANT_REQUIRE_CONTEXT'\n")
    assert "R7" in _rules_for(fake, "MODE = os.environ.get('TEST_DB_BACKEND')\n")
    assert "R7" in _rules_for(fake, "DSN = os.environ.get('PG_TEST_DSN')\n")


def test_r6_adapter_regex_and_patterns_detected_only_in_adapter_files():
    source = (
        "import re\n"
        "PAT = re.compile(r'x')\n"
        "PG_FORBIDDEN_PATTERNS = ()\n"
        "SQLITE_PATTERNS: tuple = ()\n"
    )
    adapter_rules = _rules_for("meta/core/sql_adapters.py", source)
    assert "R6" in adapter_rules
    assert "R6" not in _rules_for("meta/core/new_ssot_fake.py", source)


def test_provider_profile_whitelist_allows_pg_specific_imports_and_literals():
    source = (
        "from meta.core.pg_rls import GUC_TENANT_ID\n"
        "DSN_ENV = 'PG_DSN'\n"
        "SNAP = 'generated_schema_pg.sql'\n"
        "if backend == 'pg':\n"
        "    pass\n"
    )
    for rel in (
        "meta/core/backend_profiles/pg.py",
        "meta/core/dialect_strategies/pg.py",
        "meta/core/ops_providers/pg_ops.py",
    ):
        assert _rules_for(rel, source) == set(), rel

    # 白名单不得宽泛排除整个 meta/core 或非 pg 的 profile 文件
    assert "R1" in _rules_for("meta/core/backend_profiles/sqlite.py", source)
    core_rules = _rules_for("meta/core/not_provider.py", source)
    assert {"R3", "R4", "R5"} <= core_rules


def test_stable_key_survives_line_drift(tmp_path):
    target = tmp_path / "meta" / "core" / "drift_fake.py"
    target.parent.mkdir(parents=True)
    target.write_text(
        "def f(backend):\n"
        "    if backend == 'pg':\n"
        "        return 1\n",
        encoding="utf-8",
    )
    before = ssot.scan_project(tmp_path)
    assert [e["rule"] for e in before] == ["R3"]

    target.write_text(
        "\n\n# moved down\n"
        "def f(backend):\n"
        "    if backend == 'pg':\n"
        "        return 1\n",
        encoding="utf-8",
    )
    after = ssot.scan_project(tmp_path)
    assert [_entry_id(e) for e in before] == [_entry_id(e) for e in after]
    assert after[0]["line_at_snapshot"] > before[0]["line_at_snapshot"]


# --------------------------------------------------------------------------
# CLI 退出码 / 基线只降不升
# --------------------------------------------------------------------------

def test_cli_check_current_repo_and_deterministic_output(repo_check_json, tmp_path):
    payload = repo_check_json
    assert payload["status"] == "ok"
    assert payload["new_violations"] == []
    assert payload["stale_baseline_entries"] == []
    assert payload["current_count"] == payload["baseline_count"]

    # 确定性/文本输出用小型临时项目验证，避免重复全仓扫描。
    (tmp_path / "meta" / "core").mkdir(parents=True)
    (tmp_path / "meta" / "core" / "module.py").write_text(
        "def f(backend):\n"
        "    if backend == 'pg':\n"
        "        return 1\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"
    init = _run_cli(
        "--update-baseline",
        "--reason",
        "determinism fixture",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert init.returncode == 0, init.stderr

    first = _run_cli(
        "--check",
        "--format",
        "json",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    second = _run_cli(
        "--check",
        "--format",
        "json",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert first.stdout == second.stdout

    text = _run_cli(
        "--check",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert text.returncode == 0, text.stderr
    assert "[SSOT] current=" in text.stdout


def test_cli_injected_new_file_violation_returns_1_with_metadata(tmp_path):
    (tmp_path / "meta" / "core").mkdir(parents=True)
    (tmp_path / "meta" / "core" / "new_module.py").write_text(
        "def resolve(backend):\n"
        "    if backend == 'pg':\n"
        "        return 'pg'\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"
    _write_json(baseline, _empty_baseline_payload())

    result = _run_cli(
        "--check",
        "--format",
        "json",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 1, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "drift"
    assert payload["new_violations"]
    violation = payload["new_violations"][0]
    assert violation["rule"] == "R3"
    assert violation["file"] == "meta/core/new_module.py"
    entry = violation["entry"]
    for field in ("owner", "removal_phase", "reason"):
        assert entry[field]
    assert entry["key"]

    text = _run_cli(
        "--check",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert text.returncode == 1
    assert "owner=" in text.stdout
    assert "removal_phase=" in text.stdout


def test_cli_usage_and_baseline_errors_return_2(tmp_path):
    missing = tmp_path / "missing.json"
    result = _run_cli("--check", "--baseline", str(missing))
    assert result.returncode == 2
    assert "[ERROR]" in result.stderr

    bad = tmp_path / "bad.json"
    payload = _empty_baseline_payload()
    payload["schema_version"] = 999
    _write_json(bad, payload)
    result = _run_cli("--check", "--baseline", str(bad))
    assert result.returncode == 2
    assert "schema_version" in result.stderr

    result = _run_cli("--update-baseline")
    assert result.returncode == 2
    assert "--reason" in result.stderr

    result = _run_cli("--help")
    assert result.returncode == 0
    assert "--update-baseline" in result.stdout
    assert "只降不升" in result.stdout
    assert "--allow-add" in result.stdout


def test_cli_update_baseline_requires_reason_and_refuses_widening(tmp_path):
    (tmp_path / "meta" / "core").mkdir(parents=True)
    source = tmp_path / "meta" / "core" / "module.py"
    baseline = tmp_path / "baseline.json"
    source.write_text(
        "def f(backend):\n"
        "    if backend == 'pg':\n"
        "        return 1\n",
        encoding="utf-8",
    )

    # 初始冻结允许创建基线
    result = _run_cli(
        "--update-baseline",
        "--reason",
        "initial freeze",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 0, result.stderr
    assert baseline.is_file()
    initial = json.loads(baseline.read_text(encoding="utf-8"))
    assert len(initial["entries"]) == 1
    assert ssot.load_baseline(baseline)["snapshot_date"] == "2026-12-28"

    # 无 --reason 不得写基线
    before_text = baseline.read_text(encoding="utf-8")
    result = _run_cli(
        "--update-baseline",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 2
    assert baseline.read_text(encoding="utf-8") == before_text

    # 新增违规后 --check 必失败
    source.write_text(
        "def f(backend):\n"
        "    if backend == 'pg':\n"
        "        return 1\n"
        "    if backend == 'sqlite':\n"
        "        return 2\n",
        encoding="utf-8",
    )
    result = _run_cli("--check", "--root", str(tmp_path), "--baseline", str(baseline))
    assert result.returncode == 1

    # 默认拒绝放宽基线
    result = _run_cli(
        "--update-baseline",
        "--reason",
        "try widen",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 1
    assert "refusing to widen baseline" in result.stderr
    assert baseline.read_text(encoding="utf-8") == before_text

    # 显式 --allow-add 才允许放宽（人工评审）
    result = _run_cli(
        "--update-baseline",
        "--reason",
        "reviewed widen",
        "--allow-add",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 0, result.stderr
    widened = ssot.load_baseline(baseline)
    assert len(widened["entries"]) == 2
    assert widened["snapshot_date"] == "2026-12-28"

    # 修复违规后 --check 报告僵尸条目；--update-baseline 只降不升
    source.write_text(
        "def f(backend):\n"
        "    if backend == 'pg':\n"
        "        return 1\n",
        encoding="utf-8",
    )
    result = _run_cli("--check", "--root", str(tmp_path), "--baseline", str(baseline))
    assert result.returncode == 1
    payload = json.loads(
        _run_cli(
            "--check",
            "--format",
            "json",
            "--root",
            str(tmp_path),
            "--baseline",
            str(baseline),
        ).stdout
    )
    assert payload["stale_baseline_entries"]

    result = _run_cli(
        "--update-baseline",
        "--reason",
        "fixed sqlite branch",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 0, result.stderr
    reduced = ssot.load_baseline(baseline)
    assert len(reduced["entries"]) == 1
    assert _run_cli("--check", "--root", str(tmp_path), "--baseline", str(baseline)).returncode == 0


# --------------------------------------------------------------------------
# WP11.4 BACKEND_SPECIFIC_MODULE_ALLOWLIST 生效扫描
# --------------------------------------------------------------------------

def _touch(path: Path, content: str = "VALUE = 1\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _allowlist_fixture(root: Path) -> None:
    _touch(
        root / "meta" / "core" / "backend_profiles" / "__init__.py",
        "BACKEND_SPECIFIC_MODULE_ALLOWLIST: tuple = (\n"
        "    {'module': 'meta.core.pg_listed', 'backend': 'pg', 'reason': 'fixture'},\n"
        ")\n",
    )


def test_backend_specific_allowlist_scan_detects_unlisted_modules(tmp_path):
    _allowlist_fixture(tmp_path)
    _touch(tmp_path / "meta" / "core" / "pg_listed.py")
    _touch(tmp_path / "meta" / "core" / "pg_new.py")
    _touch(tmp_path / "meta" / "core" / "sqlite_new.py")
    _touch(tmp_path / "meta" / "core" / "backend_profiles" / "pg.py")
    _touch(tmp_path / "meta" / "core" / "schema_ddl" / "sqlite.py")
    _touch(tmp_path / "meta" / "core" / "regular.py")
    _touch(tmp_path / "meta" / "core" / "not_backend_pgx.py")

    unlisted = ssot.scan_unlisted_backend_modules(tmp_path)
    assert [item["module"] for item in unlisted] == [
        "meta.core.backend_profiles.pg",
        "meta.core.pg_new",
        "meta.core.schema_ddl.sqlite",
        "meta.core.sqlite_new",
    ]
    assert all("/" in item["file"] for item in unlisted)

    baseline = tmp_path / "baseline.json"
    _write_json(baseline, _empty_baseline_payload())
    result = _run_cli(
        "--check",
        "--format",
        "json",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert result.returncode == 1, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "drift"
    assert payload["new_violations"] == []
    assert [item["module"] for item in payload["unlisted_backend_modules"]] == [
        "meta.core.backend_profiles.pg",
        "meta.core.pg_new",
        "meta.core.schema_ddl.sqlite",
        "meta.core.sqlite_new",
    ]

    text = _run_cli(
        "--check",
        "--root",
        str(tmp_path),
        "--baseline",
        str(baseline),
    )
    assert text.returncode == 1
    assert "unlisted_backend_modules=4" in text.stdout
    assert "meta.core.pg_new" in text.stdout


def test_real_repo_has_no_unlisted_backend_modules(repo_check_json):
    assert repo_check_json["status"] == "ok"
    assert repo_check_json["unlisted_backend_modules"] == []
