# -*- coding: utf-8 -*-
"""迁移 Config 轨适配器 / 声明版本注册表 合并测试（无 pytestmark）。

覆盖:
  · ConfigAdapter：plan 只读、缺依赖、无 compare 的 apply 拒绝、重复 apply noop、
    半安装失败清理、verify 漂移、rollback 用 rollback_ref 复原目录；
  · migration_registry：语义指纹稳定/敏感、register/check 往返、声明变更需复核、
    未登记对象上报；deprecated_from 宽限期与校验。
"""

# ALLOW_SQLITE_SYNTAX: 迁移/平台表 DDL 与 sqlite_master/PRAGMA 经 new_compat_conn 翻译，双后端已验证。
# ALLOW_RAW_SQL: 迁移验收需读取 sqlite_master 表清单。
import importlib.util
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest
import yaml

from meta.core.app_package import build_package
from meta.core.migration import errors
from meta.core.migration.artifacts import ArtifactStore
from meta.core.migration.config_adapter import ConfigAdapter
from meta.core.migration.errors import MigrationError
from meta.core.migration.kernel import compute_plan_hash
from meta.core.transition_engine import (
    Transition,
    deprecation_notices,
    validate_schema,
)
from meta.tools import migration_registry

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv("TENANT_GUARD_STRICT", raising=False)
    monkeypatch.delenv("TENANT_REQUIRE_CONTEXT", raising=False)


def _load_v292():
    path = REPO_ROOT / "meta" / "migrations" / "v292__app_deployments.py"
    spec = importlib.util.spec_from_file_location("v292_app_deployments", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def platform_db(tmp_path):
    from meta.tests.test_db_support import new_compat_conn

    ds = new_compat_conn("platform.db", tmp_path=tmp_path)
    try:
        assert _load_v292().migrate_conn(ds) is True
        ds.commit()
        assert _load_v292().verify_conn(ds) is True
        yield tmp_path / "platform.db", ds
    finally:
        ds.close()


def _make_package(tmp_path, app_id="demo_app", version="1.0.0",
                  bo_ids=("thing",), requires=None, dependencies=None,
                  dist="dist"):
    """构造一个真实 .bip 包（app 目录名 == app_id）。"""
    app_dir = tmp_path / "src" / app_id
    if app_dir.exists():
        import shutil

        shutil.rmtree(app_dir)
    (app_dir / "schemas").mkdir(parents=True, exist_ok=True)

    raw = {
        "id": app_id,
        "name": "%s 应用" % app_id,
        "version": version,
        "vendor": "internal",
        "description": "迁移测试应用",
        "schemas": ["schemas/%s.yaml" % bo for bo in bo_ids],
        "blueprints": [],
        "permission_namespace": app_id,
        "database": {"file": "data/%s.db" % app_id},
        "menu": {"portal_mount": {"code": "app_%s" % app_id, "order": 500}},
        "product_binding": {"mode": "fixed", "product_code": app_id.upper()},
    }
    if requires:
        raw["requires"] = requires
    if dependencies:
        raw["dependencies"] = [
            {"app": dep, "optional": False} for dep in dependencies]

    (app_dir / "app.yaml").write_text(
        yaml.safe_dump({"app": raw}, allow_unicode=True), encoding="utf-8")
    for bo in bo_ids:
        (app_dir / "schemas" / ("%s.yaml" % bo)).write_text(
            yaml.safe_dump({"id": bo, "name": bo, "table_name": "%ss" % bo},
                           allow_unicode=True),
            encoding="utf-8")
    return build_package(app_dir, tmp_path / dist)


def _corrupt_package(path):
    """篡改包内 app.yaml 但不更新 manifest.json → 解包校验失败。"""
    with zipfile.ZipFile(path) as archive:
        entries = [(info.filename, archive.read(info.filename))
                   for info in archive.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            if name == "app.yaml":
                data = data.replace(b"version: 1.0.0", b"version: 9.9.9")
            archive.writestr(name, data)


class _Ctx:
    run_id = 7
    should_cancel = False


def _adapter(ds, tmp_path):
    return ConfigAdapter(
        ds, artifact_store=ArtifactStore(str(tmp_path / "artifacts")))


def _plan(adapter, tmp_path, releases, scope="dev", env="default", **options):
    payload = {
        "kind": "config",
        "mode": "plan",
        "target": scope,
        "options": dict(
            options,
            releases=[str(path) for path in releases],
            apps_root=str(tmp_path / "apps"),
            env=env),
    }
    plan = adapter.plan(_Ctx(), payload)
    plan.plan_hash = compute_plan_hash(plan)
    return plan


def _rows(ds):
    cursor = ds.execute(
        "SELECT app_id, release_id, version, package_sha256, env, status, "
        "previous_version, rollback_ref, plan_hash "
        "FROM app_deployments ORDER BY id")
    keys = [item[0] for item in cursor.description]
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def _table_names(ds):
    return {row[0] for row in ds.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def test_plan_is_read_only(tmp_path, platform_db):
    _, ds = platform_db
    bip = _make_package(tmp_path)
    adapter = _adapter(ds, tmp_path)

    plan = _plan(adapter, tmp_path, [bip])

    assert plan.kind == "config"
    assert [(step.object, step.action) for step in plan.steps] == [
        ("demo_app", "install")]
    step = plan.steps[0]
    assert step.params["bip"] == str(bip)
    assert step.params["version"] == "1.0.0"
    assert step.params["package_sha256"]

    assert not (tmp_path / "apps").exists()
    assert "installed_apps" not in _table_names(ds)
    assert _rows(ds) == []


def test_plan_rejects_missing_dependency(tmp_path, platform_db):
    _, ds = platform_db
    bip = _make_package(tmp_path, bo_ids=("thing",),
                        requires={"bo": ["ghost_bo"]})

    with pytest.raises(MigrationError) as exc:
        _plan(_adapter(ds, tmp_path), tmp_path, [bip])

    assert exc.value.code == errors.DEPENDENCY_MISSING
    assert "ghost_bo" in str(exc.value)


def test_apply_without_compare_is_rejected(tmp_path, platform_db):
    _, ds = platform_db
    bip = _make_package(tmp_path)
    adapter = _adapter(ds, tmp_path)
    plan = _plan(adapter, tmp_path, [bip])

    with pytest.raises(MigrationError) as exc:
        adapter.apply(_Ctx(), plan)

    assert exc.value.code == errors.COMPARE_REQUIRED
    assert not (tmp_path / "apps" / "demo_app").exists()
    assert _rows(ds) == []


def test_repeat_apply_same_version_is_noop(tmp_path, platform_db):
    _, ds = platform_db
    bip = _make_package(tmp_path)
    adapter = _adapter(ds, tmp_path)
    plan = _plan(adapter, tmp_path, [bip])

    assert adapter.compare(_Ctx(), plan).ok is True
    first = adapter.apply(_Ctx(), plan)
    assert first[0].ok is True and first[0].affected == 1
    assert len(_rows(ds)) == 1

    again = _plan(adapter, tmp_path, [bip])
    assert again.steps[0].action == "noop"
    assert adapter.compare(_Ctx(), again).ok is True
    second = adapter.apply(_Ctx(), again)
    assert second[0].ok is True and second[0].affected == 0

    # 旧计划重复 apply 也不能产生第二行登记
    third = adapter.apply(_Ctx(), plan)
    assert third[0].affected == 0
    assert len(_rows(ds)) == 1


def test_partial_failure_keeps_no_applied_row(tmp_path, platform_db):
    _, ds = platform_db
    app_a = _make_package(tmp_path, app_id="app_a", bo_ids=("thing_a",))
    app_b = _make_package(tmp_path, app_id="app_b", bo_ids=("thing_b",))
    adapter = _adapter(ds, tmp_path)
    plan = _plan(adapter, tmp_path, [app_a, app_b])
    assert [step.object for step in plan.steps] == ["app_a", "app_b"]
    assert adapter.compare(_Ctx(), plan).ok is True

    _corrupt_package(app_b)

    with pytest.raises(MigrationError) as exc:
        adapter.apply(_Ctx(), plan)
    assert exc.value.code == errors.APPLY_FAILED
    assert "app_b" in str(exc.value)

    rows = _rows(ds)
    a_rows = [row for row in rows if row["app_id"] == "app_a"]
    b_rows = [row for row in rows if row["app_id"] == "app_b"]
    assert len(a_rows) == 1 and a_rows[0]["status"] == "partial"
    assert b_rows == []


def test_verify_detects_target_drift(tmp_path, platform_db):
    _, ds = platform_db
    bip = _make_package(tmp_path)
    adapter = _adapter(ds, tmp_path)
    plan = _plan(adapter, tmp_path, [bip])
    adapter.compare(_Ctx(), plan)
    adapter.apply(_Ctx(), plan)

    apps_root = tmp_path / "apps"
    yaml_path = apps_root / "demo_app" / "app.yaml"
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    raw["app"]["version"] = "9.9.9"
    yaml_path.write_text(
        yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")

    report = adapter.verify(_Ctx(), plan)
    assert report.ok is False
    assert report.checked == 1
    mismatch = report.mismatches[0]
    assert mismatch["code"] == errors.TARGET_DRIFT
    assert mismatch["expected"] == "1.0.0"
    assert mismatch["actual"] == "9.9.9"

    import shutil

    shutil.rmtree(apps_root / "demo_app")
    missing = adapter.verify(_Ctx(), plan)
    assert missing.ok is False
    assert missing.mismatches[0]["code"] == errors.TARGET_DRIFT


def test_rollback_restores_backup_directory(tmp_path, platform_db):
    from meta.core.app_loader import load_manifest

    _, ds = platform_db
    v1 = _make_package(tmp_path)
    adapter = _adapter(ds, tmp_path)
    plan1 = _plan(adapter, tmp_path, [v1])
    assert adapter.compare(_Ctx(), plan1).ok is True
    adapter.apply(_Ctx(), plan1)

    v2 = _make_package(tmp_path, version="2.0.0")
    plan2 = _plan(adapter, tmp_path, [v2])
    assert plan2.steps[0].action == "upgrade"
    assert plan2.steps[0].params["previous_version"] == "1.0.0"
    assert adapter.compare(_Ctx(), plan2).ok is True
    adapter.apply(_Ctx(), plan2)

    v2_row = next(row for row in _rows(ds) if row["version"] == "2.0.0")
    assert v2_row["previous_version"] == "1.0.0"
    assert v2_row["rollback_ref"]
    assert Path(v2_row["rollback_ref"]).is_dir()

    results = adapter.rollback(_Ctx(), plan2)
    assert len(results) == 1
    assert results[0].ok is True and results[0].affected == 1

    apps_root = tmp_path / "apps"
    assert load_manifest(apps_root / "demo_app").version == "1.0.0"
    rolled = next(row for row in _rows(ds)
                  if row["status"] == "rolled_back")
    assert rolled["release_id"] == v2_row["release_id"]
    assert rolled["rollback_ref"] == "2.0.0"
    assert adapter.verify(_Ctx(), plan2).ok is True


def test_failed_install_restores_backup_and_removes_partial(tmp_path, platform_db):
    """FR-004：安装中途失败时不留半安装目录，旧版本目录复原。"""
    import shutil

    _, ds = platform_db
    apps_root = tmp_path / "apps"
    app_dir = apps_root / "demo_app"
    app_dir.mkdir(parents=True)
    (app_dir / "old.txt").write_text("old", encoding="utf-8")
    bip = _make_package(tmp_path)

    def _failing_install(bip_path, apps_root=None, data_source=None, force=False):
        root = Path(apps_root)
        backup = root / "_backup" / "demo_app-20260101000000"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(root / "demo_app"), str(backup))
        partial = root / "demo_app"
        partial.mkdir(parents=True)
        (partial / "half.txt").write_text("half", encoding="utf-8")
        raise RuntimeError("boom")

    adapter = ConfigAdapter(
        ds, artifact_store=ArtifactStore(str(tmp_path / "artifacts")),
        installer=_failing_install)
    plan = _plan(adapter, tmp_path, [bip], allow_drift=True)
    # 目标端已存在未登记目录 → compare 报漂移，allow_drift 放行 apply
    assert adapter.compare(_Ctx(), plan).ok is False

    with pytest.raises(MigrationError):
        adapter.apply(_Ctx(), plan)

    assert not (app_dir / "half.txt").exists()
    assert (app_dir / "old.txt").read_text(encoding="utf-8") == "old"


# ── 声明版本 / 迁移注册表 / deprecated_from 宽限期 ─────────────────────

BO_ID = 'demo'
BASE = Transition(object_type=BO_ID, action='submit', from_states=('draft',),
                  to_state='submitted')


def test_fingerprint_is_stable():
    assert (migration_registry.transitions_fingerprint([BASE])
            == migration_registry.transitions_fingerprint([BASE]))


def test_fingerprint_changes_with_semantics():
    changed = Transition(object_type=BO_ID, action='submit',
                         from_states=('draft', 'legacy'), to_state='submitted')

    assert (migration_registry.transitions_fingerprint([BASE])
            != migration_registry.transitions_fingerprint([changed]))


def test_register_and_check_roundtrip(tmp_path):
    registry = tmp_path / 'registry.yaml'
    declared = {BO_ID: [BASE]}

    migration_registry.register(declared, path=registry)
    assert migration_registry.check(declared, registry) == []

    entry = migration_registry.load_registry(registry)['objects'][BO_ID]
    assert entry['declaration_version'] == 1


def test_declaration_change_requires_review(tmp_path):
    registry = tmp_path / 'registry.yaml'
    migration_registry.register({BO_ID: [BASE]}, path=registry)

    changed = {BO_ID: [Transition(object_type=BO_ID, action='submit',
                                  from_states=('draft', 'legacy'),
                                  to_state='submitted')]}
    issues = migration_registry.check(changed, registry)

    assert issues and '已变更' in issues[0]

    migration_registry.register(changed, path=registry)
    entry = migration_registry.load_registry(registry)['objects'][BO_ID]
    assert entry['declaration_version'] == 2
    assert migration_registry.check(changed, registry) == []


def test_unregistered_object_is_reported(tmp_path):
    registry = tmp_path / 'registry.yaml'
    issues = migration_registry.check({BO_ID: [BASE]}, registry)

    assert issues and '未登记' in issues[0]


def test_deprecated_from_within_grace_has_notice():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_from=('draft',),
                            deprecated_until='2999-12-31')

    notices = deprecation_notices([transition], today=date(2026, 11, 23))

    assert notices and '宽限期' in notices[0]
    assert validate_schema(BO_ID, [transition], ['draft', 'submitted']) == []


def test_expired_deprecation_is_error():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_from=('draft',),
                            deprecated_until='2000-01-01')

    problems = validate_schema(BO_ID, [transition], ['draft', 'submitted'])

    assert problems and '宽限期已' in problems[0]


def test_deprecated_from_must_be_subset_of_from():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_from=('legacy',),
                            deprecated_until='2999-12-31')

    problems = validate_schema(BO_ID, [transition], ['draft', 'submitted'])

    assert problems and 'deprecated_from 不在 from' in problems[0]


def test_deprecated_until_requires_deprecated_from():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_until='2999-12-31')

    problems = validate_schema(BO_ID, [transition], ['draft', 'submitted'])

    assert problems and '缺少 deprecated_from' in problems[0]

# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
