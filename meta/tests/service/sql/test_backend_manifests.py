# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 与正则字面量用于验证 manifest excluded_patterns 匹配 AUTOINCREMENT 等 SQLite 模式
"""Per-backend manifest 契约、生成器、加载器与棘轮测试（Phase 1.6 WP4）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP4

验证:
- 各已注册后端 manifest schema、元数据完整性、文件/测试 nodeid 存在；
- PG 快照计数（ready/excluded/compat/dialect_diffs/CI 核心文件）与 SQLite scope=all；
- 旧登记表兼容视图与 manifest 一致（迁移期过渡对比）；
- 加载器 fail-closed、深拷贝隔离与缓存清理；
- 生成器确定性、源数据校验失败与 CLI 退出码 0/1/2；
- excluded 条目只降不升棘轮（基于 backend_manifest_baseline.json）。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from meta.core import backend_contracts as contracts
from meta.core import backend_manifests as manifests
from meta.core import backend_profiles as profiles
from meta.core import backend_test_registry as registry
from meta.core import db_backends as db

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
GENERATOR_PATH = REPO_ROOT / "scripts" / "gen_backend_manifests.py"
MATRIX_PATH = REPO_ROOT / "scripts" / "ci_backend_matrix.py"
BASELINE_PATH = (
    REPO_ROOT
    / "docs"
    / "specs"
    / "spec-tenant-pg-rls-2026-12-16"
    / "backend_manifest_baseline.json"
)

_spec = importlib.util.spec_from_file_location(
    "gen_backend_manifests_under_test", GENERATOR_PATH
)
generator = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generator)

SNAPSHOT_DATE = "2027-01-02"
EXPECTED_PG_CI_CORE = (
    "meta/tests/service/sql/test_db_backends_contract.py",
    "meta/tests/service/sql/test_dialect_compat_matrix.py",
    "meta/tests/service/tenant/test_tenant_core_all.py",
    "meta/tests/service/tenant/test_tenant_isolation.py",
    "meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py",
)
METADATA_FIELDS = ("reason", "owner", "removal_phase")
RATCHET_CATEGORIES = (
    "excluded_tests",
    "excluded_scaffolds",
)
STABLE_KEY_FIELD = {
    "excluded_tests": "test",
    "excluded_scaffolds": "target",
}


@pytest.fixture(autouse=True)
def _reset_manifest_cache():
    manifests.clear_cache()
    yield
    manifests.clear_cache()


def _run_generator(*args):
    return subprocess.run(
        [sys.executable, str(GENERATOR_PATH), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _minimal_manifest(backend="pg", **overrides):
    data = {
        "schema_version": 1,
        "backend": backend,
        "scope_mode": "allowlist",
        "source_snapshot_date": SNAPSHOT_DATE,
        "ready_test_files": [
            {
                "path": "meta/tests/service/sql/test_backend_manifests.py",
                "reason": "ready",
                "owner": "test-infra",
                "removal_phase": "Phase 5",
            }
        ],
        "excluded_tests": [],
        "excluded_scaffolds": [],
        "excluded_patterns": [],
        "compat_objects": [],
        "dialect_diffs": [],
        "ci_core_test_files": [],
    }
    data.update(overrides)
    return data


def _write_manifest(directory: Path, backend: str, payload) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("%s.json" % backend)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return path


def _nodeid_exists(nodeid: str) -> bool:
    file_part, _, symbol = nodeid.partition("::")
    target = REPO_ROOT / file_part
    if not target.is_file():
        return False
    if not symbol:
        return True
    test_name = symbol.split("::")[-1].split("[", 1)[0]
    tree = ast.parse(target.read_text(encoding="utf-8"), filename=str(target))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == test_name:
                return True
    return False


def _assert_entry_metadata(category, entry):
    for field in METADATA_FIELDS:
        assert isinstance(entry.get(field), str) and entry[field].strip(), (
            "%s 条目缺少元数据 %s: %r" % (category, field, entry)
        )


def _stable_keys(entries, category):
    field = STABLE_KEY_FIELD[category]
    return [entry[field] for entry in entries]


def _ratchet_violations(baseline, backend, category, current_keys):
    allowed = set(baseline["backends"][backend][category]["keys"])
    return sorted(key for key in set(current_keys) if key not in allowed)


# --------------------------------------------------------------------------
# Manifest schema 契约
# --------------------------------------------------------------------------

def test_manifest_schema_contract_for_every_registered_backend():
    for backend in contracts.list_backends():
        data = manifests.load_manifest(backend)
        assert list(data.keys()) == list(manifests.MANIFEST_KEYS)
        assert data["schema_version"] == manifests.MANIFEST_SCHEMA_VERSION == 1
        assert data["backend"] == backend
        assert data["scope_mode"] in (
            manifests.SCOPE_ALLOWLIST,
            manifests.SCOPE_ALL,
        )
        assert data["source_snapshot_date"] == SNAPSHOT_DATE
        assert re.match(r"^\d{4}-\d{2}-\d{2}$", data["source_snapshot_date"])

        ready_paths = [entry["path"] for entry in data["ready_test_files"]]
        assert len(ready_paths) == len(set(ready_paths))
        for entry in data["ready_test_files"]:
            rel = entry["path"]
            assert rel.endswith(".py") and not rel.startswith("/"), rel
            assert (REPO_ROOT / rel).is_file(), "ready 测试文件不存在: %s" % rel
            _assert_entry_metadata("ready_test_files", entry)

        ci_paths = [entry["path"] for entry in data["ci_core_test_files"]]
        assert len(ci_paths) == len(set(ci_paths))
        for entry in data["ci_core_test_files"]:
            rel = entry["path"]
            assert rel.endswith(".py") and not rel.startswith("/"), rel
            assert (REPO_ROOT / rel).is_file(), "CI 核心测试文件不存在: %s" % rel
            assert rel in ready_paths, "CI 核心文件未在 ready_test_files 内: %s" % rel
            _assert_entry_metadata("ci_core_test_files", entry)

        for category in RATCHET_CATEGORIES:
            entries = data[category]
            keys = _stable_keys(entries, category)
            assert len(keys) == len(set(keys)), "%s 条目重复" % category
            for entry in entries:
                _assert_entry_metadata(category, entry)

        pattern_ids = [entry["id"] for entry in data["excluded_patterns"]]
        assert len(pattern_ids) == len(set(pattern_ids))
        for entry in data["excluded_patterns"]:
            _assert_entry_metadata("excluded_patterns", entry)
            re.compile(entry["regex"])

        compat_names = [entry["name"] for entry in data["compat_objects"]]
        assert len(compat_names) == len(set(compat_names))
        for entry in data["compat_objects"]:
            for field in ("name", "backend", "kind", "statement"):
                assert isinstance(entry.get(field), str) and entry[field].strip()
            _assert_entry_metadata("compat_objects", entry)

        diff_ids = [entry["id"] for entry in data["dialect_diffs"]]
        assert len(diff_ids) == len(set(diff_ids))
        for entry in data["dialect_diffs"]:
            for field in ("id", "sqlite", "pg", "impl"):
                assert isinstance(entry.get(field), str) and entry[field].strip()
            resolved = contracts.resolve_dialect_diff_impl(entry["impl"])
            assert resolved.backend in contracts.BACKEND_PROFILES
            assert resolved.kind in ("strategy", "compat", "boundary")
            if resolved.kind in ("strategy", "compat"):
                assert callable(resolved.handler)
            assert entry["tests"], "dialect_diff tests 不能为空: %s" % entry["id"]
            for nodeid in entry["tests"]:
                assert _nodeid_exists(nodeid), (
                    "dialect_diff 测试 nodeid 不存在: %s" % nodeid
                )
            _assert_entry_metadata("dialect_diffs", entry)


def test_pg_and_sqlite_snapshot_counts():
    pg = manifests.load_manifest(contracts.BACKEND_PG)
    assert pg["scope_mode"] == manifests.SCOPE_ALLOWLIST
    assert len(pg["ready_test_files"]) == len(
        registry.TEST_READY_FILES[contracts.BACKEND_PG]
    )
    assert len(pg["excluded_tests"]) == 0
    assert len(pg["excluded_scaffolds"]) == len(registry.SQLITE_ONLY_SCAFFOLDS)
    assert len(pg["excluded_patterns"]) == len(registry.SQLITE_ONLY_PATTERNS)
    expected_compat = [
        obj
        for obj in profiles.TEST_COMPAT_OBJECTS
        if obj.get("backend") in (None, contracts.BACKEND_PG)
    ]
    assert len(pg["compat_objects"]) == len(expected_compat) == 6
    assert len(pg["dialect_diffs"]) == len(contracts.DIALECT_DIFFS) == 19
    assert len(pg["ci_core_test_files"]) == len(EXPECTED_PG_CI_CORE) == 5
    assert {entry["path"] for entry in pg["ci_core_test_files"]} == set(
        EXPECTED_PG_CI_CORE
    )

    sqlite = manifests.load_manifest(contracts.BACKEND_SQLITE)
    assert sqlite["scope_mode"] == manifests.SCOPE_ALL
    for key in (
        "ready_test_files",
        "excluded_tests",
        "excluded_scaffolds",
        "excluded_patterns",
        "compat_objects",
        "ci_core_test_files",
    ):
        assert sqlite[key] == [], "SQLite scope=all 时 %s 必须为空" % key
    assert len(sqlite["dialect_diffs"]) == len(contracts.DIALECT_DIFFS) == 19


def test_legacy_registry_views_match_manifest():
    pg = manifests.load_manifest(contracts.BACKEND_PG)
    assert db.PG_READY_TEST_FILES == registry.TEST_READY_FILES[contracts.BACKEND_PG]
    assert db.ready_test_files(contracts.BACKEND_SQLITE) == ()
    assert manifests.ready_test_files(contracts.BACKEND_SQLITE) == ()
    assert set(manifests.ready_test_files(contracts.BACKEND_PG)) == set(
        db.PG_READY_TEST_FILES
    )

    for category, field, legacy in (
        ("excluded_tests", "test", registry.SQLITE_ONLY_TESTS),
        ("excluded_scaffolds", "target", registry.SQLITE_ONLY_SCAFFOLDS),
        ("excluded_patterns", "id", registry.SQLITE_ONLY_PATTERNS),
    ):
        manifest_map = {
            entry[field]: {
                key: entry[key]
                for key in (field, "kind", "regex") + METADATA_FIELDS
                if key in entry
            }
            for entry in pg[category]
        }
        legacy_map = {
            entry[field]: {
                key: entry[key]
                for key in (field, "kind", "regex") + METADATA_FIELDS
                if key in entry
            }
            for entry in legacy
        }
        assert manifest_map == legacy_map, "%s 与旧登记表不一致" % category

    compat_map = {entry["name"]: entry for entry in pg["compat_objects"]}
    legacy_compat = {
        obj["name"]: obj
        for obj in profiles.TEST_COMPAT_OBJECTS
        if obj.get("backend") in (None, contracts.BACKEND_PG)
    }
    assert set(compat_map) == set(legacy_compat)
    for name, legacy_entry in legacy_compat.items():
        for field in ("backend", "kind", "statement") + METADATA_FIELDS:
            assert compat_map[name][field] == legacy_entry[field], (
                "compat_objects[%s].%s 不一致" % (name, field)
            )

    diff_map = {entry["id"]: entry for entry in pg["dialect_diffs"]}
    legacy_diff_map = {entry["id"]: entry for entry in contracts.DIALECT_DIFFS}
    assert set(diff_map) == set(legacy_diff_map)
    for diff_id, legacy_entry in legacy_diff_map.items():
        for field in ("sqlite", "pg", "impl") + METADATA_FIELDS:
            assert diff_map[diff_id][field] == legacy_entry[field], (
                "dialect_diffs[%s].%s 不一致" % (diff_id, field)
            )
        assert set(diff_map[diff_id]["tests"]) == set(legacy_entry["tests"])


def test_loader_readiness_and_reason_queries():
    sample_ready = "meta/tests/service/sql/test_backend_manifests.py"
    assert manifests.is_ready(contracts.BACKEND_PG, sample_ready) is True
    assert manifests.is_ready(
        contracts.BACKEND_PG, sample_ready + "::test_manifest_schema_contract_for_every_registered_backend"
    ) is True
    assert manifests.is_ready(
        contracts.BACKEND_PG, sample_ready.replace("/", "\\")
    ) is True
    assert manifests.is_ready(
        contracts.BACKEND_PG, "meta/tests/service/sql/not_registered_test.py"
    ) is False
    assert manifests.is_ready(
        contracts.BACKEND_SQLITE, "meta/tests/anything/not_registered.py"
    ) is True

    if registry.SQLITE_ONLY_TESTS:
        excluded = registry.SQLITE_ONLY_TESTS[0]
        assert manifests.excluded_test_reason(
            contracts.BACKEND_PG, excluded["test"]
        ) == excluded["reason"]
    assert manifests.excluded_test_reason(
        contracts.BACKEND_PG, "meta/tests/nonexistent_test.py::test_x"
    ) is None

    scaffold = registry.SQLITE_ONLY_SCAFFOLDS[0]
    assert manifests.excluded_scaffold_reason(
        contracts.BACKEND_PG, scaffold["target"]
    ) == scaffold["reason"]
    module_scaffold = next(
        entry for entry in registry.SQLITE_ONLY_SCAFFOLDS if "::" not in entry["target"]
    )
    assert manifests.excluded_scaffold_reason(
        contracts.BACKEND_PG, module_scaffold["target"] + "::symbol"
    ) == module_scaffold["reason"]
    assert manifests.excluded_scaffold_reason(
        contracts.BACKEND_PG, "meta.tests.not_a_scaffold"
    ) is None

    assert manifests.excluded_pattern_hits(
        contracts.BACKEND_PG,
        "CREATE TABLE demo (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    ) == ("autoincrement",)
    assert manifests.excluded_pattern_hits(contracts.BACKEND_PG, "") == ()


# --------------------------------------------------------------------------
# 加载器 fail-closed / 拷贝与缓存
# --------------------------------------------------------------------------

def test_loader_unknown_backend_fails_closed():
    with pytest.raises(manifests.BackendManifestError):
        manifests.load_manifest("mysql")
    with pytest.raises(manifests.BackendManifestError):
        manifests.manifest_path("mysql")
    with pytest.raises(contracts.BackendConfigError):
        manifests.load_manifest("")


def test_loader_missing_manifest_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(manifests, "MANIFEST_DIR", tmp_path)
    with pytest.raises(manifests.BackendManifestError, match="manifest 缺失"):
        manifests.load_manifest(contracts.BACKEND_PG)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{not json", "读取/解析失败"),
        (_minimal_manifest(schema_version=2), "schema_version 不匹配"),
        (_minimal_manifest(backend="sqlite"), "backend 字段与文件名不一致"),
        (_minimal_manifest(scope_mode="partial"), "scope_mode 非法"),
        (_minimal_manifest(source_snapshot_date="2026/12/28"), "source_snapshot_date 非法"),
        (_minimal_manifest(extra_field=1), "字段集合不匹配"),
        (
            _minimal_manifest(
                ready_test_files=[
                    {
                        "path": "meta/tests/a.py",
                        "owner": "test-infra",
                        "removal_phase": "Phase 5",
                    }
                ]
            ),
            "缺少字段",
        ),
        (
            _minimal_manifest(
                excluded_tests=[
                    {
                        "test": "meta/tests/a.py::test_x",
                        "reason": "r",
                        "owner": "o",
                        "removal_phase": "p",
                    },
                    {
                        "test": "meta/tests/a.py::test_x",
                        "reason": "r2",
                        "owner": "o",
                        "removal_phase": "p",
                    },
                ]
            ),
            "条目重复",
        ),
        (
            _minimal_manifest(
                excluded_patterns=[
                    {
                        "id": "bad",
                        "regex": "(",
                        "reason": "r",
                        "owner": "o",
                        "removal_phase": "p",
                    }
                ]
            ),
            "非法正则",
        ),
        (
            _minimal_manifest(
                dialect_diffs=[
                    {
                        "id": "empty_tests",
                        "sqlite": "a",
                        "pg": "b",
                        "impl": "meta/core/sql_adapters.py::x",
                        "tests": [],
                        "reason": "r",
                        "owner": "o",
                        "removal_phase": "p",
                    }
                ]
            ),
            "tests 必须为非空数组",
        ),
    ],
)
def test_loader_validation_failures(monkeypatch, tmp_path, payload, message):
    monkeypatch.setattr(manifests, "MANIFEST_DIR", tmp_path)
    _write_manifest(tmp_path, contracts.BACKEND_PG, payload)
    with pytest.raises(manifests.BackendManifestError, match=message):
        manifests.load_manifest(contracts.BACKEND_PG)


def test_loader_returns_copies_and_cache_can_be_cleared(monkeypatch, tmp_path):
    monkeypatch.setattr(manifests, "MANIFEST_DIR", tmp_path)
    path = _write_manifest(
        tmp_path,
        contracts.BACKEND_PG,
        _minimal_manifest(
            excluded_patterns=[
                {
                    "id": "autoinc",
                    "regex": r"\bAUTOINCREMENT\b",
                    "reason": "r",
                    "owner": "o",
                    "removal_phase": "p",
                }
            ]
        ),
    )
    first = manifests.load_manifest(contracts.BACKEND_PG)
    first["ready_test_files"].clear()
    first["excluded_patterns"][0]["reason"] = "tampered"
    second = manifests.load_manifest(contracts.BACKEND_PG)
    assert second["ready_test_files"]
    assert second["excluded_patterns"][0]["reason"] == "r"

    entries = manifests.excluded_patterns(contracts.BACKEND_PG)
    entries[0]["reason"] = "mutated-copy"
    assert manifests.excluded_patterns(contracts.BACKEND_PG)[0]["reason"] == "r"

    path.write_text("{broken", encoding="utf-8")
    # 缓存命中时仍返回上次成功解析的数据
    assert manifests.load_manifest(contracts.BACKEND_PG)["excluded_patterns"]
    manifests.clear_cache()
    with pytest.raises(manifests.BackendManifestError, match="读取/解析失败"):
        manifests.load_manifest(contracts.BACKEND_PG)


def test_loader_and_contracts_do_not_import_meta_tests():
    for module in (contracts, manifests):
        tree = ast.parse(
            Path(module.__file__).read_text(encoding="utf-8"),
            filename=module.__file__,
        )
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
        assert not any(
            name == "meta.tests" or name.startswith("meta.tests.")
            for name in imported
        ), "%s 不得 import meta.tests" % module.__name__


# --------------------------------------------------------------------------
# 生成器与 CLI
# --------------------------------------------------------------------------

def test_generator_matches_committed_manifests_and_is_deterministic():
    for backend in contracts.list_backends():
        built = generator.build_manifest(backend)
        loaded = manifests.load_manifest(backend)
        assert built == loaded
        dumped = generator.dump_manifest(built)
        assert dumped == generator.dump_manifest(generator.build_manifest(backend))
        on_disk = (
            REPO_ROOT
            / generator.MANIFEST_DIR_REL
            / ("%s.json" % backend)
        ).read_text(encoding="utf-8")
        assert dumped == on_disk


def test_generator_rejects_invalid_source_entries(monkeypatch):
    with pytest.raises(generator.ManifestGenerationError):
        generator.build_manifest("mysql")

    monkeypatch.setattr(
        generator.registry,
        "TEST_READY_FILES",
        {
            contracts.BACKEND_PG: (
                {
                    "path": "meta/tests/x.py",
                    "owner": "test-infra",
                    "removal_phase": "Phase 5",
                },
            )
        },
    )
    with pytest.raises(generator.ManifestGenerationError, match="reason"):
        generator.build_manifest(contracts.BACKEND_PG)
    monkeypatch.undo()

    monkeypatch.setattr(
        generator.registry,
        "SQLITE_ONLY_TESTS",
        (
            {
                "test": "meta/tests/x.py::test_a",
                "reason": "r",
                "owner": "o",
                "removal_phase": "p",
            },
            {
                "test": "meta/tests/x.py::test_a",
                "reason": "r2",
                "owner": "o",
                "removal_phase": "p",
            },
        ),
    )
    with pytest.raises(generator.ManifestGenerationError, match="条目重复"):
        generator.build_manifest(contracts.BACKEND_PG)
    monkeypatch.undo()

    monkeypatch.setattr(
        generator.contracts,
        "DIALECT_DIFFS",
        (
            {
                "id": "empty_tests",
                "sqlite": "a",
                "pg": "b",
                "impl": "meta/core/sql_adapters.py::x",
                "tests": [],
                "reason": "r",
                "owner": "o",
                "removal_phase": "p",
            },
        ),
    )
    with pytest.raises(generator.ManifestGenerationError, match="tests 不能为空"):
        generator.build_manifest(contracts.BACKEND_PG)
    monkeypatch.undo()


def test_generator_cli_check_and_write(tmp_path):
    ok = _run_generator("--check")
    assert ok.returncode == 0, ok.stderr
    assert "[MANIFEST] ok" in ok.stdout

    written = _run_generator("--write", "--root", str(tmp_path))
    assert written.returncode == 0, written.stderr
    assert (tmp_path / "meta" / "core" / "backend_manifests" / "pg.json").is_file()
    assert (tmp_path / "meta" / "core" / "backend_manifests" / "sqlite.json").is_file()

    checked = _run_generator("--check", "--root", str(tmp_path))
    assert checked.returncode == 0, checked.stderr

    pg_path = tmp_path / "meta" / "core" / "backend_manifests" / "pg.json"
    pg_path.write_text(
        pg_path.read_text(encoding="utf-8").replace(
            '"scope_mode": "allowlist"', '"scope_mode": "all"'
        ),
        encoding="utf-8",
    )
    drift = _run_generator("--check", "--root", str(tmp_path))
    assert drift.returncode == 1
    assert "drift detected" in drift.stderr
    assert "修复" in drift.stderr

    pg_path.unlink()
    missing = _run_generator("--check", "--root", str(tmp_path))
    assert missing.returncode == 1
    assert "missing manifest" in missing.stderr

    only_pg_root = tmp_path / "only_pg"
    only_pg_root.mkdir()
    only_pg = _run_generator("--write", "--backend", "pg", "--root", str(only_pg_root))
    assert only_pg.returncode == 0, only_pg.stderr
    assert (only_pg_root / "meta" / "core" / "backend_manifests" / "pg.json").is_file()
    assert not (
        only_pg_root / "meta" / "core" / "backend_manifests" / "sqlite.json"
    ).exists()

    bad_backend = _run_generator("--check", "--backend", "mysql")
    assert bad_backend.returncode == 2
    assert "[ERROR]" in bad_backend.stderr

    missing_root = _run_generator("--check", "--root", str(tmp_path / "nope"))
    assert missing_root.returncode == 2

    helped = _run_generator("--help")
    assert helped.returncode == 0
    assert "--check" in helped.stdout


# --------------------------------------------------------------------------
# excluded 只降不升棘轮
# --------------------------------------------------------------------------

def test_excluded_ratchet_baseline_schema_and_subset():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["schema_version"] == 1
    assert baseline["snapshot_date"] == SNAPSHOT_DATE
    assert baseline["policy"]["only_decrease"] is True
    assert baseline["policy"]["match_by"] == "stable_key"
    assert "excluded_patterns" not in baseline["policy"]["scope"]
    assert set(baseline["backends"]) == set(contracts.list_backends())
    assert baseline["backends"][contracts.BACKEND_PG]["excluded_tests"] == {
        "count": 0,
        "keys": [],
    }

    for backend in contracts.list_backends():
        data = manifests.load_manifest(backend)
        for category in RATCHET_CATEGORIES:
            base = baseline["backends"][backend][category]
            assert base["count"] == len(base["keys"])
            assert base["keys"] == sorted(set(base["keys"]))
            current = _stable_keys(data[category], category)
            assert len(current) == len(set(current))
            assert len(current) == len(data[category])
            violations = _ratchet_violations(baseline, backend, category, current)
            assert not violations, (
                "%s/%s 新增 excluded 条目未评审（只降不升）: %s"
                % (backend, category, violations)
            )


def test_excluded_ratchet_detects_injected_entry_and_allows_removal():
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    category = "excluded_tests"
    current = list(baseline["backends"][contracts.BACKEND_PG][category]["keys"])
    assert _ratchet_violations(
        baseline, contracts.BACKEND_PG, category, current
    ) == []

    injected = current + ["meta/tests/injected_test.py::test_new_sqlite_only"]
    violations = _ratchet_violations(
        baseline, contracts.BACKEND_PG, category, injected
    )
    assert violations == ["meta/tests/injected_test.py::test_new_sqlite_only"]

    removed = current[1:]
    assert _ratchet_violations(
        baseline, contracts.BACKEND_PG, category, removed
    ) == []


def test_sqlite_only_tests_frozen_empty():
    """债务清零后冻结为空（防回潮）：registry / manifest / 基线三处一致归零。"""
    assert registry.SQLITE_ONLY_TESTS == ()
    pg = manifests.load_manifest(contracts.BACKEND_PG)
    assert pg["excluded_tests"] == []
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert baseline["backends"][contracts.BACKEND_PG]["excluded_tests"] == {
        "count": 0,
        "keys": [],
    }
    assert baseline["snapshot_date"] == SNAPSHOT_DATE


def test_pattern_registry_contract():
    """SQLITE_ONLY_PATTERNS 元数据齐全、id 唯一、severity 取值合法且与 manifest 一致。"""
    seen = set()
    valid_severities = ("low", "medium", "high")
    for entry in registry.SQLITE_ONLY_PATTERNS:
        for field in ("id", "regex", "reason", "owner", "removal_phase"):
            assert isinstance(entry.get(field), str) and entry[field].strip(), (
                "pattern %r 缺少元数据 %s" % (entry, field)
            )
        re.compile(entry["regex"])
        assert entry["id"] not in seen, "pattern id 重复: %s" % entry["id"]
        seen.add(entry["id"])
        if "severity" in entry:
            assert entry["severity"] in valid_severities, entry
    pg = manifests.load_manifest(contracts.BACKEND_PG)
    assert len(pg["excluded_patterns"]) == len(registry.SQLITE_ONLY_PATTERNS)
    assert {entry["id"] for entry in pg["excluded_patterns"]} == seen


# --------------------------------------------------------------------------
# WP11.1 CI 矩阵派生 / WP11.2 strict 计划 / WP11.3 schema-check 闭环
# --------------------------------------------------------------------------

def _run_matrix(*args):
    return subprocess.run(
        [sys.executable, str(MATRIX_PATH), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_ci_backend_matrix_derived_from_manifest_and_profiles(tmp_path):
    result = _run_matrix("--json")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["schema_version"] == 1

    entries = data["matrix"]["include"]
    assert [entry["backend"] for entry in entries] == [contracts.BACKEND_PG]
    pg_entry = entries[0]
    profile = contracts.get_profile(contracts.BACKEND_PG)
    expected_files = " ".join(manifests.ci_core_test_files(contracts.BACKEND_PG))
    assert pg_entry["label"] == (profile.display_name or profile.name)
    assert pg_entry["status"] == profile.status
    assert pg_entry["test_files"] == expected_files
    assert set(pg_entry["test_files"].split()) == set(EXPECTED_PG_CI_CORE)
    assert data["backends"][contracts.BACKEND_SQLITE]["test_files"] == []

    files = _run_matrix("--files", "pg")
    assert files.returncode == 0, files.stderr
    assert files.stdout.strip() == expected_files

    sqlite_files = _run_matrix("--files", "sqlite")
    assert sqlite_files.returncode == 0, sqlite_files.stderr
    assert sqlite_files.stdout.strip() == ""

    bad = _run_matrix("--files", "mysql")
    assert bad.returncode == 2

    checked = _run_matrix("--check")
    assert checked.returncode == 0, checked.stderr
    assert "[MATRIX] ok" in checked.stdout

    output_file = tmp_path / "github_output.txt"
    written = _run_matrix("--github-output", str(output_file))
    assert written.returncode == 0, written.stderr
    lines = output_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("backend_matrix=")
    matrix_payload = json.loads(lines[0].split("=", 1)[1])
    assert matrix_payload == data["matrix"]
    assert _run_matrix("--json").stdout == result.stdout


def test_tests_workflow_matrix_driven_without_hardcoded_core_files():
    workflow_text = (REPO_ROOT / ".github/workflows/tests.yml").read_text(
        encoding="utf-8"
    )
    for path in EXPECTED_PG_CI_CORE:
        assert path not in workflow_text, path
    assert "ci_core_test_files('pg')" not in workflow_text
    assert "ci_core_test_files(\"pg\")" not in workflow_text

    workflow = yaml.safe_load(workflow_text)
    jobs = workflow["jobs"]

    prepare = jobs["backend-matrix"]
    assert prepare["outputs"]["backend_matrix"] == (
        "${{ steps.matrix.outputs.backend_matrix }}"
    )
    prepare_runs = "\n".join(
        step.get("run", "") for step in prepare["steps"]
    )
    assert "scripts/ci_backend_matrix.py --check" in prepare_runs
    assert 'scripts/ci_backend_matrix.py --github-output "$GITHUB_OUTPUT"' in prepare_runs

    pg_job = jobs["backend-pg"]
    assert pg_job["needs"] == "backend-matrix"
    assert "${{ matrix.label }}" in pg_job["name"]
    assert pg_job["strategy"]["matrix"] == (
        "${{ fromJSON(needs.backend-matrix.outputs.backend_matrix) }}"
    )
    assert pg_job["env"]["TEST_DB_BACKEND"] == "${{ matrix.backend }}"
    pg_runs = "\n".join(step.get("run", "") for step in pg_job["steps"])
    assert "pytest ${{ matrix.test_files }} -q --tb=short" in pg_runs

    strict_job = jobs["backend-pg-strict"]
    assert strict_job["needs"] == "backend-matrix"
    assert strict_job["continue-on-error"] is True
    assert strict_job["strategy"]["matrix"] == (
        "${{ fromJSON(needs.backend-matrix.outputs.backend_matrix) }}"
    )
    assert strict_job["env"]["TEST_DB_BACKEND"] == "${{ matrix.backend }}"
    assert strict_job["env"]["PG_TEST_COMPAT"] == "0"
    strict_steps = {step.get("name"): step for step in strict_job["steps"]}
    assert strict_steps["Run ${{ matrix.label }} strict (compat disabled) suites"][
        "id"
    ] == "strict_tests"
    summary_step = strict_steps["Strict observer result summary"]
    assert summary_step["if"] == "always()"
    summary_run = summary_step["run"]
    assert "$GITHUB_STEP_SUMMARY" in summary_run
    assert "${{ steps.strict_tests.outcome }}" in summary_run
    assert "${{ matrix.backend }}" in summary_run


def test_schema_check_workflow_profile_loop_and_artifact_gates():
    workflow_text = (REPO_ROOT / ".github/workflows/schema-check.yml").read_text(
        encoding="utf-8"
    )
    workflow = yaml.safe_load(workflow_text)
    schema_job = workflow["jobs"]["schema-drift"]
    runs = "\n".join(step.get("run", "") for step in schema_job["steps"])

    assert "python -m meta.tools.sync_schema --check --against snapshot" in runs
    assert "sync_schema --check --source" not in runs
    assert "python scripts/gen_backend_manifests.py --check" in runs
    assert "python scripts/check_db_ssot.py --check" in runs
    assert "python meta/tools/pg_readiness_report.py --check" in runs
    assert "--write" not in runs
    check_steps = [
        step["run"]
        for step in schema_job["steps"]
        if "sync_schema --check" in step.get("run", "")
    ]
    assert len(check_steps) == 1
    assert "--generate" not in check_steps[0]
    assert "generated_schema" not in check_steps[0]

    required_paths = (
        "meta/core/backend_contracts.py",
        "meta/core/backend_profiles/**",
        "meta/core/backend_manifests/**",
        "meta/core/schema_ddl/**",
        "meta/core/migration_providers/**",
        "meta/core/dialect_strategies/**",
        "meta/core/ops_providers/**",
        "meta/core/runtime_providers/**",
        "meta/core/isolation_providers/**",
        "scripts/ci_backend_matrix.py",
        "scripts/check_db_ssot.py",
        "docs/specs/spec-tenant-pg-rls-2026-12-16/backend_manifest_baseline.json",
        "docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json",
    )
    for path in required_paths:
        assert workflow_text.count("'%s'" % path) >= 2, path
