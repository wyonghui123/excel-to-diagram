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

import dataclasses
from pathlib import Path
from types import MappingProxyType

import pytest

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
        impl_file = entry["impl"].split("::", 1)[0]
        assert (REPO_ROOT / impl_file).is_file(), "impl 文件不存在: %s" % impl_file
        assert entry["tests"], "DIALECT_DIFFS[%s] 未映射测试" % entry["id"]
        for nodeid in entry["tests"]:
            path_part, _, func_part = nodeid.partition("::")
            assert func_part, "测试 nodeid 缺少函数名: %s" % nodeid
            test_file = REPO_ROOT / path_part
            assert test_file.is_file(), "映射测试文件不存在: %s" % path_part
            assert ("def %s(" % func_part) in test_file.read_text(encoding="utf-8"), (
                "映射测试函数不存在: %s" % nodeid
            )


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
    assert db.PG_READY_TEST_FILES, "PG 就绪套件白名单不能为空"
    assert len(db.PG_READY_TEST_FILES) == len(set(db.PG_READY_TEST_FILES))
    for rel in db.PG_READY_TEST_FILES:
        assert rel.endswith(".py") and not rel.startswith("/"), rel
        assert (REPO_ROOT / rel).is_file(), "PG 就绪套件不存在: %s" % rel
    # G1 门禁三套核心租户测试必须在白名单内
    for core in (
        "meta/tests/service/tenant/test_tenant_core_all.py",
        "meta/tests/service/tenant/test_tenant_isolation.py",
        "meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py",
    ):
        assert core in db.PG_READY_TEST_FILES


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

    for name in ("scripts/build-deploy-package.sh", "scripts/build-deploy-package.ps1"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "verify_release_pg_artifacts.py" in text, name
        assert "PG_ARTIFACTS_VERIFIED.json" in text, name


def test_p1_ci_pg_compat_strict_observer_job_configured():
    workflow = (REPO_ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
    assert "backend-pg-strict:" in workflow
    block = workflow[workflow.index("backend-pg-strict:"):]
    assert "continue-on-error: true" in block
    assert "PG_TEST_COMPAT: '0'" in block


def test_p1_sync_integration_db_is_backend_aware():
    text = (REPO_ROOT / "scripts/sync-integration-db.ps1").read_text(encoding="utf-8")
    assert "validate_deploy_topology.py" in text
    assert "print-backend" in text
    assert "pg_restore" in text
