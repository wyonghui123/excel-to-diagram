# -*- coding: utf-8 -*-
"""WP10 后端插件契约测试（profile + 7 类 provider + manifest 门禁 + 真入口冒烟）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP10.2
     docs/specs/spec-tenant-pg-rls-2026-12-16/backend-plugin-checklist.md

职责:
- 验证 fake 插件注册前不污染生产注册表、校验/重复注册/缺失 provider 负例；
- 验证 6+1 类 provider 的最小可消费能力（DDL/迁移/隔离/运行时/运维/测试）；
- 验证 test_entry --db=fake 白名单门禁与真实子进程冒烟（含 manifest 就绪校验）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta.core import backend_contracts as contracts
from meta.core import backend_manifests as manifests
from meta.core.datasource import create_runtime_data_source
from meta.core.models import FieldType, MetaField, MetaObject, ObjectType
from meta.core.runtime_providers import RuntimeContext
from meta.core.schema_generator import SchemaGenerator
from meta.tests import fake_backend_plugin as plugin
from meta.tests import fake_test_provider
from meta.tests import test_db_support as tds

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
SMOKE_FILE = 'meta/tests/service/sql/test_fake_backend_smoke.py'


@pytest.fixture
def fake_registered(monkeypatch):
    """在用例窗口内显式注册 fake profile/adapter，结束后完整还原全局状态。"""
    saved_profiles = contracts.BACKEND_PROFILES
    saved_adapters = dict(contracts._ADAPTER_FACTORIES)
    saved_override = contracts._RUNTIME_OVERRIDE
    saved_providers = dict(tds._PROVIDERS)
    saved_runtime_hook = tds._RUNTIME_HOOK
    saved_manifest_dir = manifests.MANIFEST_DIR

    contracts.register_profile(plugin.build_profile(), allow_override=True)
    contracts.register_adapter('fake', plugin.create_adapter, allow_override=True)
    try:
        yield plugin
    finally:
        contracts.BACKEND_PROFILES = saved_profiles
        contracts._ADAPTER_FACTORIES.clear()
        contracts._ADAPTER_FACTORIES.update(saved_adapters)
        contracts._RUNTIME_OVERRIDE = saved_override
        contracts.clear_provider_cache()
        tds._PROVIDERS.clear()
        tds._PROVIDERS.update(saved_providers)
        tds._RUNTIME_HOOK = saved_runtime_hook
        manifests.MANIFEST_DIR = saved_manifest_dir
        manifests.clear_cache()


def _write_fake_manifest(directory: Path, ready_files, scope_mode='allowlist'):
    data = {
        'schema_version': 1,
        'backend': 'fake',
        'scope_mode': scope_mode,
        'source_snapshot_date': '2026-12-29',
        'ready_test_files': [
            {
                'path': path,
                'reason': 'WP10 fake backend smoke',
                'owner': 'platform-core',
                'removal_phase': 'Phase 5',
            }
            for path in ready_files
        ],
        'excluded_tests': [],
        'excluded_scaffolds': [],
        'excluded_patterns': [],
        'compat_objects': [],
        'dialect_diffs': [],
        'ci_core_test_files': [],
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'fake.json').write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


# ---------------------------------------------------------------------------
# 注册前 / 负例
# ---------------------------------------------------------------------------


def test_import_does_not_register_fake_profile():
    with pytest.raises(contracts.BackendConfigError):
        contracts.get_profile('fake')
    assert 'fake' not in contracts.BACKEND_PROFILES
    assert plugin.build_profile().status == contracts.STATUS_EXPERIMENTAL
    assert contracts.validate_profile(plugin.build_profile()) is None


def test_import_subprocess_has_no_side_effect_registration():
    code = (
        'import meta.tests.fake_backend_plugin as p, meta.tests.fake_test_provider as t; '
        'from meta.core import backend_contracts as c; '
        'assert "fake" not in c.BACKEND_PROFILES; '
        'assert p.build_profile().name == "fake"'
    )
    env = os.environ.copy()
    env['PYTHONPATH'] = str(REPO_ROOT) + os.pathsep + env.get('PYTHONPATH', '')
    proc = subprocess.run(
        [sys.executable, '-c', code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr


def test_experimental_without_providers_or_notes_rejected():
    profile = plugin.build_profile()
    stripped = profile.__class__(
        **{
            **{f.name: getattr(profile, f.name) for f in profile.__dataclass_fields__.values()},
            'providers': {},
            'capability_notes': {},
        }
    )
    with pytest.raises(contracts.BackendCapabilityError):
        contracts.validate_profile(stripped)


def test_supported_without_isolation_or_capabilities_rejected():
    profile = plugin.build_profile()
    caps = profile.capabilities
    bad_caps = caps.__class__(
        **{
            **{f.name: getattr(caps, f.name) for f in caps.__dataclass_fields__.values()},
            'isolation_mechanism': 'row_filter_app_only',
            'rls_force': False,
        }
    )
    bad = profile.__class__(
        **{
            **{f.name: getattr(profile, f.name) for f in profile.__dataclass_fields__.values()},
            'status': contracts.STATUS_SUPPORTED,
            'capabilities': bad_caps,
            'min_version': 1,
        }
    )
    with pytest.raises(contracts.BackendConfigError):
        contracts.validate_profile(bad)


def test_missing_provider_raises_provider_missing_error(fake_registered):
    profile = fake_registered.build_profile()
    partial = profile.__class__(
        **{
            **{f.name: getattr(profile, f.name) for f in profile.__dataclass_fields__.values()},
            'providers': {
                k: v for k, v in profile.providers.items() if k != 'ops'
            },
        }
    )
    contracts.register_profile(partial, allow_override=True)
    with pytest.raises(contracts.BackendProviderMissingError):
        contracts.resolve_provider('fake', 'ops')


def test_duplicate_registration_rejected(fake_registered):
    with pytest.raises(contracts.BackendConfigError):
        contracts.register_profile(plugin.build_profile())


def test_unknown_backend_fail_fast(fake_registered):
    with pytest.raises(contracts.BackendConfigError):
        contracts.get_profile('oracle')
    with pytest.raises(contracts.BackendConfigError):
        contracts.resolve_provider('oracle', 'runtime')
    with pytest.raises(contracts.BackendConfigError):
        contracts.get_adapter('oracle')


# ---------------------------------------------------------------------------
# 注册后：provider / 装配
# ---------------------------------------------------------------------------


def test_profiles_and_providers_resolve(fake_registered):
    profile = contracts.get_profile('fake')
    assert profile.status == contracts.STATUS_EXPERIMENTAL
    assert profile.capability_notes.get('missing_capabilities')
    for kind in contracts.PROVIDER_KINDS:
        provider = contracts.resolve_provider('fake', kind)
        assert provider is not None
    assert isinstance(
        contracts.resolve_provider('fake', 'dialect_strategy'),
        plugin.FakeDialectStrategy,
    )
    assert isinstance(
        contracts.resolve_provider('fake', 'schema_ddl'),
        plugin.FakeSchemaDDLProvider,
    )
    assert isinstance(
        contracts.resolve_provider('fake', 'migration'),
        plugin.FakeMigrationProvider,
    )
    assert isinstance(
        contracts.resolve_provider('fake', 'isolation'),
        plugin.FakeIsolationProvider,
    )
    assert isinstance(
        contracts.resolve_provider('fake', 'runtime'),
        plugin.FakeRuntimeProvider,
    )
    assert isinstance(
        contracts.resolve_provider('fake', 'ops'),
        plugin.FakeOpsProvider,
    )
    assert contracts.resolve_provider('fake', 'test') is fake_test_provider


def test_dialect_strategy_and_adapter_assembly(fake_registered):
    strategy = contracts.resolve_provider('fake', 'dialect_strategy')
    assert strategy.backend == 'fake'
    assert strategy.normalize_sql('SELECT 1') == 'SELECT 1'
    assert strategy.translate_statement('SELECT 1') == 'SELECT 1'
    assert strategy.forbidden_patterns('runtime') == ()
    assert strategy.forbidden_patterns('migration') == ()
    assert strategy.type_mapping()[FieldType.STRING] == 'FAKE_VARCHAR'
    assert strategy.introspect_columns(None, 'demo') == ()

    factory = contracts.get_adapter('fake')
    ds = factory(db_path='/tmp/fake.db')
    assert ds.dialect == 'fake'
    assert ds.db_path == '/tmp/fake.db'
    assert ds.execute('SELECT 1').fetchall() == []


def test_experimental_cannot_be_selected_for_runtime(fake_registered):
    with pytest.raises(contracts.BackendConfigError):
        contracts.resolve_runtime_backend(raw='fake')


def test_runtime_override_assembles_fake_data_source(
        fake_registered, monkeypatch, tmp_path):
    monkeypatch.setenv(contracts.ENV_TEST_BACKEND, 'fake')
    tds.install_runtime_override()
    ds = create_runtime_data_source(db_path=str(tmp_path / 'runtime.db'))
    assert ds.dialect == 'fake'
    assert ds.db_path == str(tmp_path / 'runtime.db')


def test_schema_ddl_generator_uses_fake_provider(fake_registered):
    obj = MetaObject(
        id='fake_order',
        name='FakeOrder',
        table_name='fake_order',
        description='fake order',
        object_type=ObjectType.ENTITY,
        fields=[
            MetaField(
                id='id',
                name='id',
                field_type=FieldType.INTEGER,
                db_column='id',
                unique=True,
            ),
            MetaField(
                id='code',
                name='code',
                field_type=FieldType.STRING,
                db_column='code',
            ),
        ],
    )
    profile = contracts.get_profile('fake')
    ddl = SchemaGenerator(profile=profile).generate_create_table(obj)
    assert 'CREATE TABLE' in ddl
    assert 'fake_order' in ddl
    assert 'FAKE_INT' in ddl
    assert 'FAKE_VARCHAR' in ddl
    assert 'FAKE_IDENTITY' in ddl


def test_migration_provider_and_dry_run_plan(fake_registered):
    provider = contracts.resolve_provider('fake', 'migration')
    assert provider.baseline_migration_name() == 'fake_baseline'
    assert 'fake_schema_migrations' in provider.migrations_table()
    assert provider.lock_config().mode == 'table'
    assert provider.compat_patterns() == ()
    assert provider.tenant_guc_name() is None
    plan = plugin.build_dry_run_plan(provider)
    assert plan['dry_run'] is True
    assert plan['baseline'] == 'fake_baseline'
    assert 'fake_schema_migrations' in plan['migrations_table']
    assert plan['lock'].mode == 'table'


def test_isolation_and_runtime_provider_hooks(fake_registered):
    isolation = contracts.resolve_provider('fake', 'isolation')
    assert isolation.mechanism() == 'none'
    assert isolation.required_rls() is False
    assert isolation.transaction_tenant_guc() is None
    assert isolation.verify_context(None) is True
    isolation.bind_transaction_tenant(None, 1)

    runtime = contracts.resolve_provider('fake', 'runtime')
    ctx = RuntimeContext(backend='fake')
    assert runtime.mechanism() == 'none'
    runtime.prepare_database(ctx)
    runtime.startup_preflight(ctx)
    runtime.configure_audit_store(ctx)
    runtime.post_startup(ctx)
    runtime.shutdown(ctx)
    assert runtime.calls == [
        'prepare_database',
        'startup_preflight',
        'configure_audit_store',
        'post_startup',
        'shutdown',
    ]
    monitor = runtime.create_health_monitor(ctx)
    snapshot = monitor.collect_snapshot()
    assert snapshot['status'] == 'ok'
    assert snapshot['backend'] == 'fake'
    assert runtime.handles_connection_string('fake://memory') is False


def test_ops_provider_health_backup_verify_restore(fake_registered, tmp_path):
    ops = contracts.resolve_provider('fake', 'ops')
    health = ops.health_checks()
    assert health['healthy'] is True
    assert health['backend'] == 'fake'
    diag = ops.diagnose()
    assert diag['healthy'] is True
    assert ops.mask_dsn('fake://user:secret@host/db') == 'fake://user:***@host/db'
    assert ops.resolve_dsn()['backend'] == 'fake'

    backup_path = tmp_path / 'backups' / 'demo.fakebak'
    result = ops.backup_to(str(backup_path))
    assert result['success'] is True
    assert backup_path.is_file()
    verify = ops.verify_backup(str(backup_path))
    assert verify['valid'] is True
    drill = ops.restore_drill(backup_path=str(backup_path))
    assert drill['ok'] is True
    assert drill['checks']['integrity_check'] == 'ok'
    assert len(ops.list_backups(str(backup_path.parent))) == 1


def test_backend_test_provider_hooks(fake_registered, tmp_path):
    provider = tds.get_provider('fake')
    assert provider is fake_test_provider
    assert provider.preflight() is None
    assert provider.prepare_test_backend(contracts.get_profile('fake'), None) == 0
    assert provider.app_scope_key() == 'fake'
    assert provider.platform_sqlite_redirect_enabled() is False
    ds = provider.make_ds(tmp_path, 'case.db')
    assert ds.dialect == 'fake'
    assert provider.case_ds_used() is True
    assert provider.app_data_source(str(tmp_path / 'app.db')).dialect == 'fake'
    seed = provider.make_seed()
    assert seed['backend'] == 'fake'
    cloned = provider.clone_seed(seed, tmp_path)
    assert cloned.dialect == 'fake'
    provider.cleanup_all()
    assert provider.active_data_source() is None
    assert provider.case_ds_used() is False
    provider.cleanup_case_state()


# ---------------------------------------------------------------------------
# test_entry 门禁 / 真实子进程 --db=fake 冒烟
# ---------------------------------------------------------------------------


def _scope_args(**overrides):
    base = dict(
        db='fake',
        all=False,
        unit=False,
        integration=False,
        fast=False,
        slow=False,
        skip=False,
        perf=False,
        profile=None,
        shard=None,
        file=None,
        single=None,
        changed=False,
        changed_files=[],
        failed=False,
        failed_nodeids=[],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_manifest_scope_gate_accepts_ready_and_rejects_unsupported(
        fake_registered, monkeypatch, tmp_path):
    from scripts import test_entry

    _write_fake_manifest(tmp_path, [SMOKE_FILE])
    monkeypatch.setattr(manifests, 'MANIFEST_DIR', tmp_path)
    manifests.clear_cache()

    assert test_entry._ready_scope_error(_scope_args(file=SMOKE_FILE)) == 0

    unsupported = _scope_args(
        file='meta/tests/service/sql/test_db_backends_contract.py')
    assert test_entry._ready_scope_error(unsupported) == 2

    broad = _scope_args(all=True)
    assert test_entry._ready_scope_error(broad) == 2

    empty = _scope_args()
    assert test_entry._ready_scope_error(empty) == 2


def test_parse_args_accepts_registered_fake_backend(
        fake_registered, monkeypatch):
    from scripts import test_entry

    monkeypatch.setattr(
        sys,
        'argv',
        [
            'test_entry.py',
            '--db=fake',
            '--port=3011',
            '--file',
            SMOKE_FILE,
        ],
    )
    args = test_entry.parse_args()
    assert args.db == 'fake'
    assert args.file == SMOKE_FILE

    monkeypatch.setattr(
        sys,
        'argv',
        ['test_entry.py', '--db=oracle', '--port=3011', '--file', SMOKE_FILE],
    )
    with pytest.raises(SystemExit):
        test_entry.parse_args()


def test_test_entry_db_fake_runs_smoke_successfully(tmp_path):
    manifest_dir = tmp_path / 'manifests'
    _write_fake_manifest(manifest_dir, [SMOKE_FILE])

    sitecustomize = tmp_path / 'sitecustomize.py'
    sitecustomize.write_text(
        '\n'.join([
            'import os, sys',
            'repo = os.environ["FAKE_REPO_ROOT"]',
            'if repo not in sys.path:',
            '    sys.path.insert(0, repo)',
            'from meta.tests import fake_backend_plugin as _p',
            'from meta.core import backend_contracts as _c',
            'from meta.core import backend_manifests as _m',
            '_c.register_profile(_p.build_profile(), allow_override=True)',
            '_c.register_adapter("fake", _p.create_adapter, allow_override=True)',
            '_m.MANIFEST_DIR = __import__("pathlib").Path(os.environ["FAKE_MANIFEST_DIR"])',
            '_m.clear_cache()',
            '',
        ]),
        encoding='utf-8',
    )

    env = os.environ.copy()
    env.pop(contracts.ENV_RUNTIME_BACKEND, None)
    env.pop(contracts.ENV_TEST_BACKEND, None)
    env['FAKE_REPO_ROOT'] = str(REPO_ROOT)
    env['FAKE_MANIFEST_DIR'] = str(manifest_dir)
    existing = env.get('PYTHONPATH', '')
    env['PYTHONPATH'] = str(tmp_path) + os.pathsep + (
        existing if existing else str(REPO_ROOT)
    )

    out_json = tmp_path / 'result.json'
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / 'scripts' / 'test_entry.py'),
            '--db=fake',
            '--port=3011',
            '--file',
            SMOKE_FILE,
            '--json',
            str(out_json),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert proc.returncode == 0, proc.stdout + '\n' + proc.stderr
    payload = json.loads(out_json.read_text(encoding='utf-8'))
    assert payload['success'] is True
    assert payload['failed'] == 0
    assert payload['errors'] == 0
