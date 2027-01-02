# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 后端契约测试，需同时断言 SQLite/PG 方言差异与兼容对象
"""多后端契约模块测试（Phase 1.5 P0 / G1.5）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.10 #16、§3.11.1、§3.12、Phase 1.5

验证:
- 后端注册表/状态/能力矩阵（supported 必须含 RLS 等必备能力）；
- pg_rls.PG_PROFILE_DEFAULTS 与注册表同源（派生别名，非二次声明）；
- 运行时 DB_BACKEND 与测试 TEST_DB_BACKEND 命名空间隔离；
- 未注册/非法后端 fail-fast，experimental 禁止生产选中；
- DSN 守卫（测试库名 *_test + 逃生口 / 运行时结构校验）；
- DIALECT_DIFFS 有界且每条映射到真实存在的双后端测试；
- TEST_COMPAT_OBJECTS / BACKEND_SPECIFIC_MODULE_ALLOWLIST 结构完整。
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import datetime
import os
import sys
from pathlib import Path
from types import MappingProxyType, ModuleType, SimpleNamespace

import pytest

from meta.core import backend_manifests as manifests
from meta.core import db_backends as db
from meta.core import pg_rls

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]


# --------------------------------------------------------------------------
# 注册表 / 状态 / 能力
# --------------------------------------------------------------------------

def test_registered_backends_and_statuses():
    assert set(db.BACKEND_PROFILES) == {db.BACKEND_SQLITE, db.BACKEND_PG}
    assert db.supported_backends() == (db.BACKEND_PG,)
    assert db.is_supported(db.BACKEND_PG) is True
    assert db.is_supported(db.BACKEND_SQLITE) is False
    assert db.get_profile(db.BACKEND_SQLITE).status == db.STATUS_RETIRED
    assert db.get_profile(db.BACKEND_PG).status == db.STATUS_SUPPORTED
    for profile in db.BACKEND_PROFILES.values():
        assert profile.status in db.ALL_STATUSES


def test_supported_backend_capabilities_and_rls_rule():
    pg_profile = db.BACKEND_PROFILES[db.BACKEND_PG]
    caps = pg_profile.capabilities
    assert caps.isolation_mechanism == "rls"
    assert db.has_rls_capability(db.BACKEND_PG) is True
    for field in db.REQUIRED_SUPPORTED_CAPABILITIES:
        assert getattr(caps, field), "supported 后端缺少能力位 %s" % field
    assert pg_profile.min_version == pg_rls.MIN_PG_VERSION

    sqlite_caps = db.BACKEND_PROFILES[db.BACKEND_SQLITE].capabilities
    assert db.has_rls_capability(db.BACKEND_SQLITE) is False
    assert sqlite_caps.isolation_mechanism != "rls"
    # 无 RLS 能力不得标记为 supported（§3.11.1.5）
    assert db.get_profile(db.BACKEND_SQLITE).status != db.STATUS_SUPPORTED


def test_validate_registry_rejects_supported_without_rls(monkeypatch):
    sqlite_profile = dataclasses.replace(
        db.BACKEND_PROFILES[db.BACKEND_SQLITE],
        status=db.STATUS_SUPPORTED,
    )
    fake = MappingProxyType({
        db.BACKEND_PG: db.BACKEND_PROFILES[db.BACKEND_PG],
        db.BACKEND_SQLITE: sqlite_profile,
    })
    monkeypatch.setattr(db, "BACKEND_PROFILES", fake)
    with pytest.raises(db.BackendConfigError, match="RLS"):
        db.validate_profile_registry()


def test_validate_registry_rejects_missing_required_capability(monkeypatch):
    pg_profile = db.BACKEND_PROFILES[db.BACKEND_PG]
    broken_caps = dataclasses.replace(pg_profile.capabilities, backup_restore=False)
    broken = dataclasses.replace(pg_profile, capabilities=broken_caps)
    fake = MappingProxyType({
        db.BACKEND_PG: broken,
        db.BACKEND_SQLITE: db.BACKEND_PROFILES[db.BACKEND_SQLITE],
    })
    monkeypatch.setattr(db, "BACKEND_PROFILES", fake)
    with pytest.raises(db.BackendConfigError, match="backup_restore"):
        db.validate_profile_registry()


# --------------------------------------------------------------------------
# 别名同源（PG_PROFILE_DEFAULTS 派生）
# --------------------------------------------------------------------------

def test_pg_profile_defaults_is_derived_alias_not_second_declaration():
    registry_defaults = dict(db.BACKEND_PROFILES[db.BACKEND_PG].env_defaults)
    assert registry_defaults["TENANT_REQUIRE_CONTEXT"] == "1"
    assert registry_defaults["TENANT_SQL_REWRITE"] == "shadow"
    assert registry_defaults["TENANT_GUARD_STRICT"] == "1"

    assert pg_rls.PG_PROFILE_DEFAULTS == registry_defaults
    assert pg_rls.pg_profile_env() == registry_defaults
    assert db.pg_profile_defaults() == registry_defaults
    # 真源只在注册表：pg_rls 模块字典里不得有重复声明
    assert "PG_PROFILE_DEFAULTS" not in vars(pg_rls)

    # 返回拷贝：调用方修改不污染注册表
    pg_rls.PG_PROFILE_DEFAULTS["TENANT_REQUIRE_CONTEXT"] = "0"
    assert db.BACKEND_PROFILES[db.BACKEND_PG].env_defaults["TENANT_REQUIRE_CONTEXT"] == "1"


# --------------------------------------------------------------------------
# 命名空间隔离 / fail-fast
# --------------------------------------------------------------------------

def test_runtime_and_test_backend_namespaces_are_isolated():
    # 运行时只认 DB_BACKEND，不读 TEST_DB_BACKEND
    assert db.resolve_runtime_backend(env={"DB_BACKEND": "pg", "TEST_DB_BACKEND": "sqlite"}) == "pg"
    assert db.resolve_runtime_backend(env={"TEST_DB_BACKEND": "pg"}) == "sqlite"
    # 测试只认 TEST_DB_BACKEND，不隐式继承 DB_BACKEND
    assert db.resolve_test_backend(env={"TEST_DB_BACKEND": "pg", "DB_BACKEND": "sqlite"}) == "pg"
    assert db.resolve_test_backend(env={"DB_BACKEND": "pg"}) == "sqlite"
    # 空值/未设 -> 默认 sqlite
    assert db.resolve_runtime_backend(env={}) == "sqlite"
    assert db.resolve_test_backend(env={}) == "sqlite"


def test_unknown_or_illegal_backend_fails_fast():
    for bad in ("oracle", "mysql", "postgresql", "", "   "):
        with pytest.raises(db.BackendConfigError):
            db.normalize_backend_name(bad)
    for bad in (None, 123, ["pg"]):
        with pytest.raises(db.BackendConfigError):
            db.normalize_backend_name(bad)
    with pytest.raises(db.BackendConfigError):
        db.get_profile("oracle")
    with pytest.raises(db.BackendConfigError):
        db.resolve_runtime_backend(raw="oracle", env={})
    with pytest.raises(db.BackendConfigError):
        db.resolve_test_backend(raw="oracle", env={})
    with pytest.raises(db.BackendConfigError):
        db.is_supported("oracle")
    with pytest.raises(db.BackendConfigError):
        db.list_backends(status="bogus")


def test_experimental_backend_rejected_for_runtime_but_allowed_in_tests(monkeypatch):
    experimental = dataclasses.replace(
        db.BACKEND_PROFILES[db.BACKEND_SQLITE],
        status=db.STATUS_EXPERIMENTAL,
    )
    fake = MappingProxyType({
        db.BACKEND_PG: db.BACKEND_PROFILES[db.BACKEND_PG],
        db.BACKEND_SQLITE: experimental,
    })
    monkeypatch.setattr(db, "BACKEND_PROFILES", fake)

    with pytest.raises(db.BackendConfigError, match="实验后端"):
        db.resolve_runtime_backend(raw="sqlite", env={})
    assert db.resolve_runtime_backend(raw="sqlite", env={}, allow_experimental=True) == "sqlite"
    # 测试命名空间可显式选用 experimental
    assert db.resolve_test_backend(raw="sqlite", env={}) == "sqlite"


# --------------------------------------------------------------------------
# DSN 守卫
# --------------------------------------------------------------------------

def test_test_dsn_requires_test_database_suffix():
    info = db.validate_test_dsn("postgresql://meta_migrator@127.0.0.1:5432/meta_test", env={})
    assert info["database"] == "meta_test"
    assert info["user"] == "meta_migrator"
    assert info["non_test_acknowledged"] is False

    with pytest.raises(db.BackendConfigError, match="_test"):
        db.validate_test_dsn("postgresql://meta_migrator@127.0.0.1:5432/meta", env={})
    with pytest.raises(db.BackendConfigError, match="_test"):
        db.validate_test_dsn("postgresql://meta_migrator@127.0.0.1:5432/meta_prod", env={})


def test_test_dsn_escape_hatch_marks_non_test():
    info = db.validate_test_dsn(
        "postgresql://u@127.0.0.1:5432/meta",
        env={db.ENV_TEST_PG_DSN_ALLOW_NON_TEST: "1"},
    )
    assert info["database"] == "meta"
    assert info["non_test_acknowledged"] is True


def test_test_dsn_env_lookup_and_scheme_validation():
    info = db.validate_test_dsn(env={db.ENV_TEST_PG_DSN: "postgres://u:p@h:5433/meta_test"})
    assert info["database"] == "meta_test"
    assert info["port"] == 5433
    assert info["password"] == "p"
    # 历史别名兼容
    info2 = db.validate_test_dsn(env={"TEST_PG_DSN": "postgresql://u@h/meta_test"})
    assert info2["database"] == "meta_test"
    # 缺失 / 非法 scheme / 缺库名
    for dsn in ("", "sqlite:///meta_test", "postgresql://u@h", "mysql://u@h/meta_test"):
        with pytest.raises(db.BackendConfigError):
            db.validate_test_dsn(dsn, env={})


def test_runtime_pg_dsn_allows_non_test_database():
    info = db.validate_runtime_pg_dsn("postgresql://meta_app:pw@db.internal:5432/meta", env={})
    assert info["database"] == "meta"
    assert info["user"] == "meta_app"
    with pytest.raises(db.BackendConfigError):
        db.validate_runtime_pg_dsn(env={})
    with pytest.raises(db.BackendConfigError):
        db.validate_runtime_pg_dsn("sqlite:///meta.db", env={})


# --------------------------------------------------------------------------
# DIALECT_DIFFS / TEST_COMPAT_OBJECTS / 白名单
# --------------------------------------------------------------------------

def test_dialect_diffs_bounded_and_each_has_real_dual_backend_test():
    ids = [entry["id"] for entry in db.DIALECT_DIFFS]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 14  # G1 已落地的翻译/兼容差异有界清单
    for entry in db.DIALECT_DIFFS:
        for key in ("id", "sqlite", "pg", "impl", "tests"):
            assert entry.get(key), "DIALECT_DIFFS[%s] 缺少 %s" % (entry.get("id"), key)
        resolved = db.resolve_dialect_diff_impl(entry["impl"])
        assert resolved.key == entry["impl"]
        assert resolved.backend in db.BACKEND_PROFILES
        assert resolved.kind in ("strategy", "compat", "boundary")
        if resolved.kind in ("strategy", "compat"):
            assert callable(resolved.handler), (
                "DIALECT_DIFFS[%s] impl 未解析到可调用实现: %s"
                % (entry["id"], entry["impl"])
            )
        assert entry["tests"], "DIALECT_DIFFS[%s] 未映射测试" % entry["id"]
        for nodeid in entry["tests"]:
            path_part, _, func_part = nodeid.partition("::")
            assert func_part, "测试 nodeid 缺少函数名: %s" % nodeid
            test_file = REPO_ROOT / path_part
            assert test_file.is_file(), "映射测试文件不存在: %s" % path_part
            tree = ast.parse(
                test_file.read_text(encoding="utf-8"), filename=str(test_file)
            )
            test_names = {
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            func_name = func_part.split("::")[-1].split("[", 1)[0]
            assert func_name in test_names, "映射测试函数不存在: %s" % nodeid


def test_test_compat_objects_registry():
    names = [obj["name"] for obj in db.TEST_COMPAT_OBJECTS]
    assert len(names) == len(set(names))
    assert any(obj["name"] == "sqlite_master" for obj in db.TEST_COMPAT_OBJECTS)
    for obj in db.TEST_COMPAT_OBJECTS:
        assert obj["kind"] in ("view", "function")
        assert obj["statement"].startswith("CREATE OR REPLACE")
        assert obj["reason"]


def test_test_compat_switch_default_on_and_env_disable():
    assert db.test_compat_enabled(env={}) is True
    assert db.test_compat_enabled(env={db.ENV_TEST_PG_COMPAT: "1"}) is True
    for off in ("0", "false", "off", "OFF", "no"):
        assert db.test_compat_enabled(env={db.ENV_TEST_PG_COMPAT: off}) is False


def test_backend_specific_module_allowlist_structure():
    seen = set()
    for entry in db.BACKEND_SPECIFIC_MODULE_ALLOWLIST:
        for key in ("module", "backend", "reason"):
            assert entry.get(key)
        assert entry["backend"] in db.BACKEND_PROFILES
        assert entry["module"] not in seen
        seen.add(entry["module"])
        assert (REPO_ROOT / (entry["module"].replace(".", "/") + ".py")).is_file(), (
            "白名单模块不存在: %s" % entry["module"]
        )


def test_pg_ready_test_files_registry_points_to_existing_files():
    manifest = manifests.load_manifest(db.BACKEND_PG)
    ready_entries = manifest["ready_test_files"]
    assert ready_entries, "PG 就绪套件 manifest 清单不能为空"
    ready_paths = [entry["path"] for entry in ready_entries]
    assert len(ready_paths) == len(set(ready_paths))
    assert set(ready_paths) == set(db.PG_READY_TEST_FILES)
    for entry in ready_entries:
        rel = entry["path"]
        assert rel.endswith(".py") and not rel.startswith("/"), rel
        assert (REPO_ROOT / rel).is_file(), "PG 就绪套件不存在: %s" % rel
        for field in ("reason", "owner", "removal_phase"):
            assert isinstance(entry.get(field), str) and entry[field].strip(), (
                "PG 就绪套件条目缺少元数据 %s: %s" % (field, rel)
            )
    # G1 门禁三套核心租户测试必须在白名单内
    for core in (
        "meta/tests/service/tenant/test_tenant_core_all.py",
        "meta/tests/service/tenant/test_tenant_isolation.py",
        "meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py",
    ):
        assert core in ready_paths
        assert manifests.is_ready(db.BACKEND_PG, core)


def test_manifest_matches_legacy_registry_views():
    manifest = manifests.load_manifest(db.BACKEND_PG)
    assert set(manifests.ready_test_files(db.BACKEND_PG)) == set(db.PG_READY_TEST_FILES)
    assert manifests.ready_test_files(db.BACKEND_SQLITE) == ()
    assert len(manifest["excluded_tests"]) == len(db.SQLITE_ONLY_TESTS)
    assert len(manifest["excluded_scaffolds"]) == len(db.SQLITE_ONLY_SCAFFOLDS)
    assert len(manifest["excluded_patterns"]) == len(db.SQLITE_ONLY_PATTERNS)
    assert {entry["name"] for entry in manifest["compat_objects"]} == {
        obj["name"]
        for obj in db.TEST_COMPAT_OBJECTS
        if obj.get("backend") in (None, db.BACKEND_PG)
    }
    assert {entry["id"] for entry in manifest["dialect_diffs"]} == {
        entry["id"] for entry in db.DIALECT_DIFFS
    }
    assert {entry["path"] for entry in manifest["ci_core_test_files"]} == set(
        manifests.ci_core_test_files(db.BACKEND_PG)
    )
    assert manifests.scope_mode(db.BACKEND_PG) == "allowlist"
    assert manifests.scope_mode(db.BACKEND_SQLITE) == "all"


# --------------------------------------------------------------------------
# [P1-4] 多 Agent 槽位 PG 隔离
# --------------------------------------------------------------------------

def test_slot_resolution_and_schema_prefix():
    assert db.SLOT_PORT_STRIDE == 20
    assert db.DEFAULT_SLOT == 0
    assert db.resolve_slot_id(env={}) == db.DEFAULT_SLOT
    assert db.resolve_slot_id(env={db.ENV_AGENT_SLOT: "2"}) == 2
    assert db.resolve_slot_id(env={db.ENV_SM_SLOT: "3"}) == 3
    # AGENT_SLOT 优先于 SM_SLOT
    assert db.resolve_slot_id(env={db.ENV_AGENT_SLOT: "1", db.ENV_SM_SLOT: "2"}) == 1
    # 端口按步长反推槽位（基准端口来自 scripts/ports.json 真源）
    import json
    ports = json.loads((REPO_ROOT / "scripts/ports.json").read_text(encoding="utf-8"))
    base_port = int(ports["backend"])
    assert db.resolve_slot_id(
        env={db.ENV_AGENT_PORT: str(base_port + db.SLOT_PORT_STRIDE)}
    ) == 1
    assert db.resolve_slot_id(env={db.ENV_AGENT_PORT: str(base_port)}) == 0
    for bad in ("-1", "abc"):
        with pytest.raises(db.BackendConfigError):
            db.resolve_slot_id(env={db.ENV_AGENT_SLOT: bad})

    assert db.pg_slot_schema_prefix(0) == "t_"
    assert db.pg_slot_schema_prefix(1) == "t_slot1_"
    assert db.pg_slot_schema_prefix(2) == "t_slot2_"
    for bad in (-1, "1"):
        with pytest.raises(db.BackendConfigError):
            db.pg_slot_schema_prefix(bad)

    assert db.pg_slot_application_name(0, base="meta") == "meta-slot0"
    assert db.pg_slot_application_name(1, base="meta") == "meta-slot1"
    assert len(db.pg_slot_application_name(1, base="x" * 80)) == 52


def test_slot_isolation_info_hides_credentials():
    info = db.pg_slot_isolation(env={
        db.ENV_AGENT_SLOT: "1",
        db.ENV_TEST_PG_DSN: "postgresql://u:secret@127.0.0.1:5432/meta_test",
    })
    assert info["slot"] == 1
    assert info["schema_prefix"] == "t_slot1_"
    assert info["application_name"].endswith("-slot1")
    assert info["test_database"] == "meta_test"
    assert "secret" not in repr(info)
    assert "u:" not in repr(info)


# --------------------------------------------------------------------------
# [P1-7] PgBouncer transaction pooling 契约
# --------------------------------------------------------------------------

def test_pgbouncer_transaction_pooling_violation_detection():
    from meta.core import sql_adapters as sa

    for bad in (
        "SET search_path = public",
        "set statement_timeout = 0",
        "RESET ALL",
        "DISCARD ALL",
        "SELECT pg_advisory_lock(1)",
        "SELECT pg_try_advisory_lock(123)",
        "SELECT pg_advisory_unlock(123)",
    ):
        assert sa.pgbouncer_transaction_pooling_violation(bad), bad
    for ok in (
        "",
        "SELECT 1",
        "SET LOCAL lock_timeout = '5000ms'",
        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
        "SET CONSTRAINTS ALL DEFERRED",
        "SELECT pg_advisory_xact_lock(42)",
        "SELECT set_config('app.tenant_id', '1', true)",
    ):
        assert sa.pgbouncer_transaction_pooling_violation(ok) is None, ok


def test_pg_adapter_execute_rejects_session_level_sql():
    from meta.core.sql_adapters import PostgreSQLAdapter

    bare = PostgreSQLAdapter.__new__(PostgreSQLAdapter)
    with pytest.raises(ValueError, match="PgBouncer"):
        bare.execute("SET search_path = public")
    with pytest.raises(ValueError, match="PgBouncer"):
        bare.execute("SELECT pg_advisory_lock(1)")


def test_pg_incompatible_sql_patterns_flag_pgbouncer_violations():
    labels = []
    samples = ("SET statement_timeout = 0", "SELECT pg_advisory_lock(1)")
    for pattern, label in db.PG_INCOMPATIBLE_SQL_PATTERNS:
        if any(pattern.search(sample) for sample in samples):
            labels.append(label)
    assert any("session-level SET" in label for label in labels)
    assert any("pg_advisory_lock" in label for label in labels)


# --------------------------------------------------------------------------
# [P1-2] PG 迁移互斥（事务级 advisory lock + SET LOCAL 超时）
# --------------------------------------------------------------------------

def test_pg_migration_advisory_lock_and_timeout_contract(monkeypatch):
    from meta.core import migration_runner as mr
    from meta.core.sql_adapters import PostgreSQLAdapter

    assert isinstance(mr.PG_MIGRATION_ADVISORY_LOCK_KEY, int)
    assert mr.PG_MIGRATION_ADVISORY_LOCK_KEY > 0
    for const in (
        mr.PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT,
        mr.PG_MIGRATION_DDL_LOCK_TIMEOUT_MS_DEFAULT,
        mr.PG_MIGRATION_STATEMENT_TIMEOUT_MS_DEFAULT,
    ):
        assert const > 0

    env_name = mr.ENV_PG_MIGRATION_LOCK_TIMEOUT_MS
    monkeypatch.delenv(env_name, raising=False)
    assert mr._env_ms(env_name, 123) == 123
    monkeypatch.setenv(env_name, "5000")
    assert mr._env_ms(env_name, 123) == 5000
    for bad in ("bad", "-5"):
        monkeypatch.setenv(env_name, bad)
        assert mr._env_ms(env_name, 123) == 123

    for method in (
        "apply_local_timeouts",
        "acquire_advisory_xact_lock",
        "release_advisory_xact_lock",
    ):
        assert callable(getattr(PostgreSQLAdapter, method, None)), method

    bare = PostgreSQLAdapter.__new__(PostgreSQLAdapter)
    bare._in_transaction = False
    bare._cursor = None
    bare._advisory_lock_conn = None
    with pytest.raises(RuntimeError):
        bare.apply_local_timeouts(lock_timeout_ms=1000)
    with pytest.raises(ValueError):
        bare.acquire_advisory_xact_lock("not-int")


# --------------------------------------------------------------------------
# [P1-1 / P1-3 / P1-5 / P1-6] 发布产物链 / 运维公共库 / CI 观察 job / 集成同步
# --------------------------------------------------------------------------

def test_p1_release_verifier_and_ops_common_lib_present():
    verify_tool = REPO_ROOT / "tools/verify_release_pg_artifacts.py"
    assert verify_tool.is_file()
    verifier_text = verify_tool.read_text(encoding="utf-8")
    assert "generated_schema_pg.sql" in verifier_text
    assert "validate_deploy_topology.py" in verifier_text

    lib_text = (REPO_ROOT / "scripts/lib/pg_ops_common.sh").read_text(encoding="utf-8")
    for fn in (
        "pg_ops_repo_root",
        "pg_ops_python",
        "pg_ops_cli",
        "resolve_db_backend",
        "is_pg_backend",
        "mask_pg_dsn",
    ):
        assert ("%s()" % fn) in lib_text, fn

    # 两打包脚本已收口为薄封装（唯一实现 = tools/lib/package_core.py，2026-12-17 A7），
    # 断言沿委托链检查：wrapper 委托 package_core，验证调用与标记名在 package_core / release_manifest。
    for name in ("scripts/build-deploy-package.sh", "scripts/build-deploy-package.ps1"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "tools.lib.package_core" in text, name
    core_text = (REPO_ROOT / "tools/lib/package_core.py").read_text(encoding="utf-8")
    assert "verify_release_pg_artifacts.py" in core_text
    assert "PG_MARKER_NAME" in core_text
    manifest_text = (REPO_ROOT / "tools/lib/release_manifest.py").read_text(encoding="utf-8")
    assert "PG_ARTIFACTS_VERIFIED.json" in manifest_text


def test_p1_ci_pg_compat_strict_observer_job_configured():
    workflow = (REPO_ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
    assert "backend-pg-strict:" in workflow

    plan_marker = "# [STRICT-CONVERSION-PLAN]"
    assert plan_marker in workflow
    plan_block = workflow[workflow.index(plan_marker):workflow.index("backend-pg-strict:")]
    for token in (
        "owner: platform-core",
        "status: observer",
        "created: 2026-12-28",
        "target_milestone: Phase 4 / G4",
        "review_due: 2027-03-31",
        "dependencies:",
    ):
        assert token in plan_block, token
    for dependency in (
        "TEST_COMPAT_OBJECTS cleared",
        "SQLite-only skipped core tests cleared",
        "PG core/extended suites stable for N consecutive runs",
        "runtime import tests = 0 and test env leaks = 0",
        "DDL / migration / ops / provider gates all green",
    ):
        assert dependency in plan_block, dependency

    block = workflow[workflow.index("backend-pg-strict:"):]
    assert "continue-on-error: true" in block
    assert "PG_TEST_COMPAT: '0'" in block
    assert "needs: backend-matrix" in block
    assert "TEST_DB_BACKEND: ${{ matrix.backend }}" in block
    assert "pytest ${{ matrix.test_files }} -q --tb=short" in block
    assert "Strict observer result summary" in block
    assert "if: always()" in block
    assert "$GITHUB_STEP_SUMMARY" in block
    assert "steps.strict_tests.outcome" in block

    review_due = datetime.date.fromisoformat(
        plan_block.split("review_due:", 1)[1].strip().split()[0]
    )
    if datetime.date.today() > review_due and "continue-on-error: true" in block:
        pytest.fail(
            "strict observer 转正计划已到期(%s)，仍需继续观察请更新 review_due "
            "并说明原因，否则移除 continue-on-error 转为阻塞门禁" % review_due
        )


def test_p1_sync_integration_db_is_backend_aware():
    text = (REPO_ROOT / "scripts/sync-integration-db.ps1").read_text(encoding="utf-8")
    assert "validate_deploy_topology.py" in text
    assert "print-backend" in text
    assert "pg_restore" in text


# --------------------------------------------------------------------------
# [Phase 1.6 WP2.4] Provider 解析 / profile 校验 / 注册
# --------------------------------------------------------------------------

def _fake_profile(base_name, **overrides):
    base = db.BACKEND_PROFILES[base_name]
    values = dict(name="fake", status=db.STATUS_RETIRED, providers=MappingProxyType({}))
    values.update(overrides)
    return dataclasses.replace(base, **values)


def _install_fake_backend(monkeypatch, profile):
    registry = dict(db.BACKEND_PROFILES)
    registry[profile.name] = profile
    monkeypatch.setattr(db, "BACKEND_PROFILES", MappingProxyType(registry))
    db.clear_provider_cache()


def test_resolve_provider_lazy_loads_caches_and_is_fail_closed(monkeypatch):
    calls = []

    def factory():
        calls.append(1)
        return object()

    module = ModuleType("_fake_provider_mod")
    module.make = factory
    monkeypatch.setitem(sys.modules, "_fake_provider_mod", module)
    _install_fake_backend(
        monkeypatch,
        _fake_profile(
            db.BACKEND_SQLITE,
            providers=MappingProxyType({
                "dialect_strategy": "_fake_provider_mod:make",
                "schema_ddl": "_fake_provider_mod:missing_attr",
                "migration": "_fake_provider_mod:not_callable",
                "isolation": "_fake_provider_mod:explode",
            }),
        ),
    )
    module.not_callable = 123

    def explode():
        raise RuntimeError("boom")

    module.explode = explode
    try:
        first = db.resolve_provider("fake", "dialect_strategy")
        second = db.resolve_provider("fake", "dialect_strategy")
        assert first is second
        assert len(calls) == 1

        with pytest.raises(db.BackendProviderMissingError, match="未知 provider 类型"):
            db.resolve_provider("fake", "bogus")
        with pytest.raises(db.BackendProviderMissingError, match="未声明"):
            db.resolve_provider("fake", "runtime")
        with pytest.raises(db.BackendProviderMissingError, match="工厂缺失"):
            db.resolve_provider("fake", "schema_ddl")
        with pytest.raises(db.BackendProviderMissingError, match="不可调用"):
            db.resolve_provider("fake", "migration")
        with pytest.raises(db.BackendProviderMissingError, match="加载失败"):
            db.resolve_provider("fake", "isolation")
    finally:
        db.clear_provider_cache()


def test_resolve_provider_rejects_cycle(monkeypatch):
    module = ModuleType("_fake_cycle_mod")

    def recurse():
        return db.resolve_provider("fake", "dialect_strategy")

    module.recurse = recurse
    monkeypatch.setitem(sys.modules, "_fake_cycle_mod", module)
    _install_fake_backend(
        monkeypatch,
        _fake_profile(
            db.BACKEND_SQLITE,
            providers=MappingProxyType({
                "dialect_strategy": "_fake_cycle_mod:recurse",
            }),
        ),
    )
    try:
        with pytest.raises(db.BackendConfigError, match="循环"):
            db.resolve_provider("fake", "dialect_strategy")
    finally:
        db.clear_provider_cache()


def test_validate_profile_provider_requirements_by_status():
    # supported 缺 provider 声明 -> 能力不满足
    supported_missing = _fake_profile(
        db.BACKEND_PG, name="pg_fake_supported", status=db.STATUS_SUPPORTED,
        providers=MappingProxyType({}),
    )
    with pytest.raises(db.BackendCapabilityError, match="缺少必需 provider"):
        db.validate_profile(supported_missing)

    # retired 缺 provider 声明同样拒绝
    retired_missing = _fake_profile(
        db.BACKEND_SQLITE, name="sqlite_fake_retired", status=db.STATUS_RETIRED,
        providers=MappingProxyType({}),
    )
    with pytest.raises(db.BackendCapabilityError, match="缺少必需 provider"):
        db.validate_profile(retired_missing)

    # experimental 缺 dialect_strategy/test 且无 capability_notes -> 拒绝
    experimental_missing = _fake_profile(
        db.BACKEND_SQLITE, name="exp_fake", status=db.STATUS_EXPERIMENTAL,
        providers=MappingProxyType({}),
        capability_notes=MappingProxyType({}),
    )
    with pytest.raises(db.BackendCapabilityError, match="实验后端"):
        db.validate_profile(experimental_missing)

    # experimental 在 capability_notes 显式声明缺项 -> 通过
    experimental_declared = _fake_profile(
        db.BACKEND_SQLITE, name="exp_fake_ok", status=db.STATUS_EXPERIMENTAL,
        providers=MappingProxyType({}),
        capability_notes=MappingProxyType({
            "dialect_strategy": "尚未实现",
            "test": "尚未实现",
        }),
    )
    db.validate_profile(experimental_declared)

    # 未知 provider 类型 -> 配置错误
    unknown_kind = _fake_profile(
        db.BACKEND_SQLITE, name="unknown_kind_fake", status=db.STATUS_EXPERIMENTAL,
        providers=MappingProxyType({"bogus": "_fake_provider_mod:make"}),
        capability_notes=MappingProxyType({
            "dialect_strategy": "尚未实现",
            "test": "尚未实现",
        }),
    )
    with pytest.raises(db.BackendConfigError, match="未知 provider 类型"):
        db.validate_profile(unknown_kind)


def test_register_profile_rejects_duplicate_and_allows_explicit_override(monkeypatch):
    original = dict(db.BACKEND_PROFILES)
    monkeypatch.setattr(db, "BACKEND_PROFILES", MappingProxyType(original))
    sqlite_profile = original[db.BACKEND_SQLITE]
    try:
        with pytest.raises(db.BackendConfigError, match="重复注册"):
            db.register_profile(sqlite_profile)
        replacement = dataclasses.replace(
            sqlite_profile, capability_notes=MappingProxyType({"note": "override"}),
        )
        db.register_profile(replacement, allow_override=True)
        assert db.BACKEND_PROFILES[db.BACKEND_SQLITE] is replacement
    finally:
        db.clear_provider_cache()


def test_allowed_dsn_env_names_derived_from_profiles(monkeypatch):
    names = db.allowed_dsn_env_names()
    assert "PG_DSN" in names
    for role_env in ("META_MIGRATOR_DSN", "META_APP_DSN", "META_OPS_DSN"):
        assert role_env in names
    assert "PG_TEST_DSN" not in names
    assert "SQLITE_DB_PATH" not in names

    custom = _fake_profile(
        db.BACKEND_SQLITE,
        name="custom_dsn",
        status=db.STATUS_RETIRED,
        dsn_env="CUSTOM_DSN",
        env_constants=MappingProxyType({"role_dsn:worker": "CUSTOM_WORKER_DSN"}),
        providers=db.BACKEND_PROFILES[db.BACKEND_SQLITE].providers,
    )
    registry = dict(db.BACKEND_PROFILES)
    registry["custom_dsn"] = custom
    monkeypatch.setattr(db, "BACKEND_PROFILES", MappingProxyType(registry))
    try:
        derived = db.allowed_dsn_env_names()
        assert "CUSTOM_DSN" in derived
        assert "CUSTOM_WORKER_DSN" in derived
    finally:
        db.clear_provider_cache()


def test_schema_snapshot_path_resolves_per_backend():
    assert db.schema_snapshot_path("sqlite").name == "generated_schema.sql"
    assert db.schema_snapshot_path("pg").name == "generated_schema_pg.sql"
    assert db.schema_snapshot_path("pg").is_file()
    with pytest.raises(db.BackendConfigError):
        db.schema_snapshot_path("unknown_backend")


# --------------------------------------------------------------------------
# [Phase 1.6 WP2.5] PG 常量/默认值经 profile 单一真源消费
# --------------------------------------------------------------------------

def test_pg_role_dsn_env_constants_match_profile():
    from meta.core.backend_profiles import pg as pg_profile

    profile = db.BACKEND_PROFILES[db.BACKEND_PG]
    assert profile.env_constants["role_dsn:" + pg_rls.ROLE_MIGRATOR] == "META_MIGRATOR_DSN"
    assert profile.env_constants["role_dsn:" + pg_rls.ROLE_APP] == "META_APP_DSN"
    assert profile.env_constants["role_dsn:" + pg_rls.ROLE_OPS] == "META_OPS_DSN"
    assert profile.env_constants["runtime_dsn"] == "PG_DSN"
    assert dict(profile.env_constants) == dict(pg_profile.ENV_CONSTANTS)
    assert pg_profile.PROFILE.env_constants == profile.env_constants


def test_sql_data_source_tenant_rewrite_mode_defaults_from_pg_profile(monkeypatch):
    from meta.core import sql_adapters

    monkeypatch.delenv(db.ENV_TENANT_SQL_REWRITE, raising=False)
    assert sql_adapters.SQLDataSource._tenant_sql_rewrite_mode() == "shadow"
    monkeypatch.setenv(db.ENV_TENANT_SQL_REWRITE, "ENFORCE")
    assert sql_adapters.SQLDataSource._tenant_sql_rewrite_mode() == "enforce"

    monkeypatch.delenv(db.ENV_TENANT_SQL_REWRITE, raising=False)
    patched = dataclasses.replace(
        sql_adapters._PG_PROFILE,
        env_defaults=MappingProxyType({db.ENV_TENANT_SQL_REWRITE: "off"}),
    )
    monkeypatch.setattr(sql_adapters, "_PG_PROFILE", patched)
    assert sql_adapters.SQLDataSource._tenant_sql_rewrite_mode() == "off"


def test_db_backends_facade_reexports_legacy_names():
    assert db.MIN_PG_VERSION == pg_rls.MIN_PG_VERSION
    assert db.ROLE_APP == pg_rls.ROLE_APP
    assert db.ROLE_MIGRATOR == pg_rls.ROLE_MIGRATOR
    assert db.ROLE_OPS == pg_rls.ROLE_OPS
    assert db._mask_dsn("postgresql://u:secret@h:5432/db") == (
        "postgresql://u:***@h:5432/db"
    )
    assert callable(db.pg_profile_defaults)
    assert hasattr(db, "TEST_COMPAT_OBJECTS")
    assert hasattr(db, "PG_INCOMPATIBLE_SQL_PATTERNS")


# --------------------------------------------------------------------------
# [Phase 1.6 WP3] 运行时覆盖钩子 / 适配器工厂 / dialect 派生 / provider 声明
# --------------------------------------------------------------------------

@contextlib.contextmanager
def _without_runtime_override():
    previous = db.get_runtime_override()
    db.clear_runtime_override()
    try:
        yield
    finally:
        db.clear_runtime_override()
        if previous is not None:
            db.register_runtime_override(previous, allow_override=True)


def test_runtime_override_hook_contract_and_routing(monkeypatch):
    from meta.core import datasource

    calls = []
    sentinel = object()

    class _Hook:
        def __init__(self, active=True):
            self._active = active

        def active(self):
            return self._active

        def create_data_source(self, backend, db_path=None):
            calls.append((backend, db_path))
            return sentinel

    with _without_runtime_override():
        assert db.get_runtime_override() is None
        assert db.is_runtime_override_active() is False
        with pytest.raises(db.BackendConfigError, match='不能为空'):
            db.register_runtime_override(None)
        with pytest.raises(db.BackendConfigError, match='必须实现'):
            db.register_runtime_override(object())

        hook = _Hook(active=True)
        db.register_runtime_override(hook)
        assert isinstance(hook, db.RuntimeTestHook)
        assert db.get_runtime_override() is hook
        monkeypatch.setenv(db.ENV_TEST_BACKEND, db.BACKEND_SQLITE)
        assert db.is_runtime_override_active() is True
        assert datasource.create_runtime_data_source(db_path='probe.db') is sentinel
        assert calls == [(db.BACKEND_SQLITE, 'probe.db')]

        with pytest.raises(db.BackendConfigError, match='已注册'):
            db.register_runtime_override(_Hook())
        replacement = _Hook(active=False)
        db.register_runtime_override(replacement, allow_override=True)
        assert db.get_runtime_override() is replacement
        assert db.is_runtime_override_active() is False


def test_preflight_fails_when_test_env_set_without_runtime_hook(monkeypatch):
    from meta.tests import test_db_support as tds

    monkeypatch.setenv(db.ENV_TEST_BACKEND, db.BACKEND_SQLITE)
    with _without_runtime_override():
        with pytest.raises(RuntimeError, match='未注册运行时覆盖钩子'):
            tds.preflight()


def test_create_runtime_data_source_production_path_uses_adapter_registry(monkeypatch):
    from meta.core import datasource

    created = []
    fake_ds = SimpleNamespace(dialect=db.BACKEND_SQLITE)

    def factory(db_path=None):
        created.append(db_path)
        return fake_ds

    factories = dict(db._ADAPTER_FACTORIES)
    factories[db.BACKEND_SQLITE] = factory
    monkeypatch.setattr(db, '_ADAPTER_FACTORIES', factories)
    monkeypatch.setenv(db.ENV_RUNTIME_BACKEND, db.BACKEND_SQLITE)
    monkeypatch.delenv(db.ENV_TEST_BACKEND, raising=False)

    with _without_runtime_override():
        assert datasource.create_runtime_data_source(db_path='probe.db') is fake_ds
        assert created == ['probe.db']
        monkeypatch.setenv(db.ENV_RUNTIME_BACKEND, 'oracle')
        with pytest.raises(db.BackendConfigError):
            datasource.create_runtime_data_source()


def test_create_runtime_data_source_forces_profile_env_and_asserts_dialect(monkeypatch):
    from meta.core import datasource

    fake_pg_ds = SimpleNamespace(dialect='postgresql')
    factories = dict(db._ADAPTER_FACTORIES)
    factories[db.BACKEND_PG] = lambda db_path=None: fake_pg_ds
    monkeypatch.setattr(db, '_ADAPTER_FACTORIES', factories)
    monkeypatch.setenv(db.ENV_RUNTIME_BACKEND, db.BACKEND_PG)
    monkeypatch.setenv(db.ENV_TENANT_SQL_REWRITE, 'off')
    monkeypatch.setenv(db.ENV_TENANT_REQUIRE_CONTEXT, '0')

    with _without_runtime_override():
        assert datasource.create_runtime_data_source() is fake_pg_ds
        assert os.environ[db.ENV_TENANT_SQL_REWRITE] == 'shadow'
        assert os.environ[db.ENV_TENANT_REQUIRE_CONTEXT] == '1'

        factories[db.BACKEND_PG] = lambda db_path=None: SimpleNamespace(dialect='sqlite')
        with pytest.raises(db.BackendConfigError, match='断言失败'):
            datasource.create_runtime_data_source()


def test_adapter_registry_fail_closed_and_override(monkeypatch):
    assert db.list_adapters() == (db.BACKEND_PG, db.BACKEND_SQLITE)
    for backend in db.list_adapters():
        assert callable(db.get_adapter(backend))
    with pytest.raises(db.BackendConfigError):
        db.get_adapter('oracle')
    with pytest.raises(db.BackendConfigError):
        db.register_adapter('oracle', lambda db_path=None: None)

    factories = dict(db._ADAPTER_FACTORIES)
    monkeypatch.setattr(db, '_ADAPTER_FACTORIES', factories)
    calls = []

    def fake_factory(db_path=None):
        calls.append(db_path)
        return 'ds'

    with pytest.raises(db.BackendConfigError, match='重复注册'):
        db.register_adapter(db.BACKEND_SQLITE, fake_factory)
    with pytest.raises(db.BackendConfigError, match='可调用'):
        db.register_adapter(db.BACKEND_SQLITE, 123, allow_override=True)
    db.register_adapter(db.BACKEND_SQLITE, fake_factory, allow_override=True)
    assert db.get_adapter(db.BACKEND_SQLITE) is fake_factory
    assert db.get_adapter(db.BACKEND_SQLITE)(db_path='p') == 'ds'
    assert calls == ['p']

    custom = _fake_profile(db.BACKEND_SQLITE, name='noadapter')
    registry = dict(db.BACKEND_PROFILES)
    registry['noadapter'] = custom
    monkeypatch.setattr(db, 'BACKEND_PROFILES', MappingProxyType(registry))
    with pytest.raises(db.BackendProviderMissingError, match='未注册适配器工厂'):
        db.get_adapter('noadapter')


def test_fake_backend_created_via_adapter_factory(monkeypatch):
    from meta.core import datasource

    fake_profile = _fake_profile(
        db.BACKEND_SQLITE,
        name='fakedb',
        status=db.STATUS_RETIRED,
        providers=db.BACKEND_PROFILES[db.BACKEND_SQLITE].providers,
        dialects=('fakedb',),
    )
    registry = dict(db.BACKEND_PROFILES)
    registry['fakedb'] = fake_profile
    monkeypatch.setattr(db, 'BACKEND_PROFILES', MappingProxyType(registry))
    factories = dict(db._ADAPTER_FACTORIES)
    monkeypatch.setattr(db, '_ADAPTER_FACTORIES', factories)
    fake_ds = SimpleNamespace(dialect='fakedb')
    db.register_adapter('fakedb', lambda db_path=None: fake_ds)
    monkeypatch.setenv(db.ENV_RUNTIME_BACKEND, 'fakedb')

    with _without_runtime_override():
        assert datasource.create_runtime_data_source() is fake_ds
        assert db.resolve_backend_for_dialect('fakedb') == 'fakedb'


def test_dialect_mapping_derived_from_profiles_and_conflict_detected(monkeypatch):
    mapping = db.dialect_to_backend_map()
    assert dict(mapping) == {
        'postgresql': 'pg',
        'postgres': 'pg',
        'pg': 'pg',
        'sqlite': 'sqlite',
        'sqlite3': 'sqlite',
    }
    assert db.resolve_backend_for_dialect(' PostgreSQL ') == db.BACKEND_PG
    assert db.resolve_backend_for_dialect('SQLite3') == db.BACKEND_SQLITE
    assert db.resolve_backend_for_dialect('mysql') is None
    assert db.resolve_backend_for_dialect(None) is None
    assert db.resolve_backend_for_dialect('') is None

    from meta.core import datasource
    assert datasource._dialect_to_backend_map() == dict(mapping)

    conflict = _fake_profile(
        db.BACKEND_SQLITE,
        name=db.BACKEND_SQLITE,
        dialects=('postgresql',),
    )
    registry = dict(db.BACKEND_PROFILES)
    registry[db.BACKEND_SQLITE] = conflict
    monkeypatch.setattr(db, 'BACKEND_PROFILES', MappingProxyType(registry))
    with pytest.raises(db.BackendConfigError, match='同时被后端'):
        db.dialect_to_backend_map()


def test_profiles_declare_required_providers_and_test_provider_capabilities():
    assert db.REQUIRED_PROVIDER_KINDS == db.PROVIDER_KINDS[:6]
    for name in (db.BACKEND_PG, db.BACKEND_SQLITE):
        profile = db.get_profile(name)
        assert profile.dialects, name
        for kind in db.REQUIRED_PROVIDER_KINDS:
            ref = profile.providers.get(kind)
            assert isinstance(ref, str) and ':' in ref, (name, kind, ref)
            module_name, _, attr_name = ref.partition(':')
            assert module_name.startswith('meta.core.'), (name, kind, ref)
            assert attr_name == 'create_provider', (name, kind, ref)

    from meta.tests import test_db_support as tds
    from meta.tests import pg_test_provider

    for method in (
        'preflight',
        'make_ds',
        'make_seed',
        'clone_seed',
        'cleanup_all',
        'cleanup_case_state',
        'prepare_test_backend',
    ):
        assert callable(getattr(tds.BackendTestProvider, method, None)), method
    sqlite_provider = tds.get_provider(db.BACKEND_SQLITE)
    assert callable(getattr(sqlite_provider, 'app_data_source', None))
    assert callable(getattr(sqlite_provider, 'app_scope_key', None))
    assert pg_test_provider.platform_sqlite_redirect_enabled() is True
    assert callable(pg_test_provider.active_data_source)
