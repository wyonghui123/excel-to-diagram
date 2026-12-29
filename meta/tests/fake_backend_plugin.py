# -*- coding: utf-8 -*-
"""WP10 实验性 fake 后端插件（仅测试使用，import 不注册）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP10.1/WP10.2

职责:
- 提供完整 6 类 provider + test provider 引用的 ``experimental`` 假后端，
  用于验证「新增后端只需 profile + provider，不改 meta/core 生产模块」；
- 提供最小可用 DDL/迁移/运行时/运维/隔离假实现与内存数据源；
- 通过 ``build_profile()`` 显式构造 profile，模块导入时不得写入注册表。

边界:
- 仅测试包使用；禁止生产 ``DB_BACKEND`` 选中（status=experimental 由契约拒绝）；
- 不 import 任何 PG/SQLite 专有模块，不读写 architecture.db。
"""

from __future__ import annotations

import re
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core.backend_contracts import (
    ENV_TEST_BACKEND,
    STATUS_EXPERIMENTAL,
    BackendCapabilities,
    BackendProfile,
    ColumnInfo,
    ForbiddenSqlPattern,
    select_forbidden_patterns,
)
from meta.core.isolation_providers import IsolationProvider
from meta.core.migration_providers import (
    P1_COLUMNS,
    MigrationLockConfig,
    MigrationProvider,
)
from meta.core.models import FieldType
from meta.core.ops_providers import OpsProvider
from meta.core.runtime_providers import RuntimeContext, RuntimeProvider
from meta.core.schema_ddl import (
    SchemaDDLProvider,
    _field_max_length,
)

__all__ = [
    'FAKE_BACKEND',
    'FAKE_TYPE_MAPPING',
    'FakeDataSource',
    'FakeDialectStrategy',
    'FakeIsolationProvider',
    'FakeMigrationProvider',
    'FakeOpsProvider',
    'FakeRuntimeProvider',
    'FakeSchemaDDLProvider',
    'build_dry_run_plan',
    'build_profile',
    'create_adapter',
    'create_dialect_provider',
    'create_isolation_provider',
    'create_migration_provider',
    'create_ops_provider',
    'create_runtime_provider',
    'create_schema_ddl_provider',
]

FAKE_BACKEND = 'fake'

FAKE_TYPE_MAPPING: Dict[Any, str] = {
    FieldType.STRING: 'FAKE_VARCHAR',
    FieldType.INTEGER: 'FAKE_INT',
    FieldType.FLOAT: 'FAKE_FLOAT',
    FieldType.BOOLEAN: 'FAKE_BOOL',
    FieldType.DATETIME: 'FAKE_DATETIME',
    FieldType.TEXT: 'FAKE_TEXT',
    FieldType.JSON: 'FAKE_JSON',
}

FAKE_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS fake_schema_migrations (
    id INTEGER PRIMARY KEY,
    migration_name VARCHAR(255) NOT NULL UNIQUE,
    checksum VARCHAR(64),
    executed_at TIMESTAMP
);
"""

_DSN_PASSWORD_RE = re.compile(r'(://[^:/@]+:)([^@]*)@')


class _FakeCursor:
    """最小游标替身（仅用于契约装配验证，不执行真实 SQL）。"""

    description: List[Any] = []
    rowcount = 0
    lastrowid = None

    def execute(self, sql: str, params=None):
        return self

    def executemany(self, sql: str, seq=None):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def fetchmany(self, size=None):
        return []

    def __iter__(self):
        return iter(())

    def close(self):
        return None


class FakeDataSource:
    """内存假数据源：只声明 dialect=fake，不连接任何真实数据库。"""

    dialect = FAKE_BACKEND

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = str(db_path) if db_path is not None else None
        self.in_transaction = False
        self.is_connected = True

    def connect(self):
        self.is_connected = True
        return self

    def disconnect(self):
        self.is_connected = False
        return None

    def close(self):
        self.is_connected = False
        return None

    def cursor(self):
        return _FakeCursor()

    def execute(self, sql: str, params=None):
        return _FakeCursor()

    def executemany(self, sql: str, seq=None):
        return _FakeCursor()

    def query(self, sql: str, params=None):
        return []

    def insert(self, table: str, data: Mapping[str, Any]):
        return 0

    def update(self, table: str, record_id: Any, data: Mapping[str, Any]):
        return 0

    def commit(self):
        self.in_transaction = False
        return None

    def rollback(self):
        self.in_transaction = False
        return None

    def begin_transaction(self):
        self.in_transaction = True
        return None

    def table_exists(self, table: str) -> bool:
        return False

    def get_table_columns(self, table: str) -> List[Any]:
        return []


class FakeDialectStrategy:
    backend = FAKE_BACKEND

    def __init__(self) -> None:
        self._rules: Tuple[ForbiddenSqlPattern, ...] = ()

    def normalize_sql(self, sql: str, has_params: bool = True) -> str:
        return sql

    def translate_statement(self, sql: str, has_params: bool = True) -> str:
        return sql

    def forbidden_patterns(
        self, scope: str = 'both'
    ) -> Tuple[ForbiddenSqlPattern, ...]:
        return select_forbidden_patterns(self._rules, scope)

    def type_mapping(self) -> Mapping[Any, str]:
        return FAKE_TYPE_MAPPING

    def introspect_columns(self, conn: Any, table: str) -> Tuple[ColumnInfo, ...]:
        return ()


class FakeSchemaDDLProvider(SchemaDDLProvider):
    backend = FAKE_BACKEND

    def type_mapping(self) -> Dict[Any, str]:
        return FAKE_TYPE_MAPPING

    def sql_type(self, field) -> str:
        if field.field_type == FieldType.STRING:
            return 'FAKE_VARCHAR({0})'.format(_field_max_length(field))
        return self.type_mapping().get(field.field_type, 'FAKE_TEXT')

    def identity_clause(self, field) -> str:
        if field.field_type == FieldType.INTEGER:
            return 'PRIMARY KEY FAKE_IDENTITY'
        return 'PRIMARY KEY'


class FakeMigrationProvider(MigrationProvider):
    backend = FAKE_BACKEND

    def baseline_paths(self):
        return ()

    def baseline_migration_name(self) -> str:
        return 'fake_baseline'

    def migrations_table(self) -> str:
        return FAKE_MIGRATIONS_TABLE

    def p1_columns(self):
        return P1_COLUMNS

    def lock_config(self) -> MigrationLockConfig:
        return MigrationLockConfig(mode='table')

    def compat_patterns(self) -> Tuple[ForbiddenSqlPattern, ...]:
        return ()

    def tenant_guc_name(self) -> Optional[str]:
        return None


class FakeIsolationProvider(IsolationProvider):
    backend = FAKE_BACKEND

    def mechanism(self) -> str:
        return 'none'


class _FakeHealthMonitor:
    def __init__(self, ctx: RuntimeContext) -> None:
        self.ctx = ctx

    def collect_snapshot(self) -> Dict[str, Any]:
        return {
            'status': 'ok',
            'backend': FAKE_BACKEND,
            'db_path': self.ctx.db_path,
        }


class FakeRuntimeProvider(RuntimeProvider):
    backend = FAKE_BACKEND
    label = 'Fake'
    is_file_based = False
    supports_runtime_init = False
    passes_db_path_to_services = False

    def __init__(self) -> None:
        self.calls: List[str] = []

    def prepare_database(self, ctx: RuntimeContext) -> None:
        self.calls.append('prepare_database')

    def startup_preflight(self, ctx: RuntimeContext) -> None:
        self.calls.append('startup_preflight')

    def server_startup_checks(self, ctx: RuntimeContext) -> None:
        self.calls.append('server_startup_checks')

    def configure_audit_store(self, ctx: RuntimeContext,
                              include_indexes: bool = False) -> None:
        self.calls.append('configure_audit_store')

    def post_startup(self, ctx: RuntimeContext) -> None:
        self.calls.append('post_startup')

    def create_health_monitor(self, ctx: RuntimeContext) -> _FakeHealthMonitor:
        self.calls.append('create_health_monitor')
        return _FakeHealthMonitor(ctx)

    def shutdown(self, ctx: RuntimeContext) -> None:
        self.calls.append('shutdown')


class FakeOpsProvider(OpsProvider):
    backend = FAKE_BACKEND
    label = 'Fake'
    is_file_based = False
    backup_suffixes = ('.fakebak',)
    can_recover_in_place = False

    def resolve_dsn(
        self,
        role: Optional[str] = None,
        dsn: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        allow_runtime_dsn: bool = True,
    ) -> Dict[str, Any]:
        return {
            'backend': FAKE_BACKEND,
            'role': role or 'app',
            'dsn': dsn or 'fake://memory',
            'masked': self.mask_dsn(dsn) if dsn else 'fake://memory',
        }

    def mask_dsn(self, dsn: Optional[str]) -> str:
        return _DSN_PASSWORD_RE.sub(r'\1***@', str(dsn or ''))

    def default_mask_dsn(self, env: Optional[Mapping[str, str]] = None) -> str:
        return 'fake://memory'

    def health_checks(
        self,
        dsn: Optional[str] = None,
        role: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        allow_test_schemas: bool = False,
    ) -> Dict[str, Any]:
        return {
            'backend': FAKE_BACKEND,
            'healthy': True,
            'overall': 'healthy',
            'checks': {'connection': {'status': 'ok'}},
            'summary': {'failed': 0},
        }

    def diagnose(
        self,
        db_path: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        return {
            'backend': FAKE_BACKEND,
            'healthy': True,
            'overall': 'healthy',
            'checks': {'file_exists': {'status': 'ok'}},
            'recommendation': 'none',
        }

    def backup(
        self,
        db_path: Optional[str] = None,
        backup_dir: Optional[str] = None,
        keep: int = 24,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        target_dir = Path(backup_dir or '.')
        target_dir.mkdir(parents=True, exist_ok=True)
        output = target_dir / 'fake_backup.fakebak'
        return self.backup_to(str(output))

    def backup_to(
        self,
        output_path: str,
        dsn: Optional[str] = None,
        role: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'FAKE-BACKUP\n')
        return {
            'success': True,
            'backend': FAKE_BACKEND,
            'path': str(path),
            'filename': path.name,
        }

    def verify_backup(
        self,
        backup_path: str,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        path = Path(backup_path)
        valid = False
        if path.is_file():
            try:
                valid = path.read_bytes().startswith(b'FAKE-BACKUP')
            except OSError:
                valid = False
        return {
            'valid': valid,
            'backend': FAKE_BACKEND,
            'path': str(path),
        }

    def restore_drill(
        self,
        backup_path: Optional[str] = None,
        dsn: Optional[str] = None,
        role: Optional[str] = None,
        scratch_db: str = 'meta_restore_drill',
        keep: bool = False,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        ok = True
        error = None
        if backup_path:
            check = self.verify_backup(backup_path, env=env)
            ok = bool(check.get('valid'))
            if not ok:
                error = 'backup invalid'
        return {
            'ok': ok,
            'backend': FAKE_BACKEND,
            'checks': {'integrity_check': 'ok' if ok else 'failed'},
            'steps': [],
            'error': error,
            'scratch_db': scratch_db,
            'dropped': True,
            'mismatches': [],
        }

    def recover(
        self,
        db_path: Optional[str] = None,
        backup_path: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> Dict[str, Any]:
        return {
            'success': False,
            'backend': FAKE_BACKEND,
            'reason': 'fake backend does not support in-place recover',
        }

    def list_backups(self, backup_dir: str) -> List[Dict[str, Any]]:
        root = Path(backup_dir)
        if not root.is_dir():
            return []
        items = []
        for path in sorted(root.glob('*.fakebak')):
            items.append({
                'path': str(path),
                'name': path.name,
                'size': path.stat().st_size,
            })
        return items

    def cleanup_old_backups(self, backup_dir: str, keep: int = 24) -> int:
        items = self.list_backups(backup_dir)
        if len(items) <= keep:
            return 0
        removed = 0
        for item in items[:len(items) - keep]:
            try:
                Path(item['path']).unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def backup_source_label(self, db_path: Optional[str] = None) -> str:
        return str(db_path or 'fake')


def create_dialect_provider() -> FakeDialectStrategy:
    return FakeDialectStrategy()


def create_schema_ddl_provider() -> FakeSchemaDDLProvider:
    return FakeSchemaDDLProvider()


def create_migration_provider() -> FakeMigrationProvider:
    return FakeMigrationProvider()


def create_isolation_provider() -> FakeIsolationProvider:
    return FakeIsolationProvider()


def create_runtime_provider() -> FakeRuntimeProvider:
    return FakeRuntimeProvider()


def create_ops_provider() -> FakeOpsProvider:
    return FakeOpsProvider()


def create_adapter(db_path=None) -> FakeDataSource:
    return FakeDataSource(db_path)


def build_profile() -> BackendProfile:
    """构造 experimental fake profile（不注册；仅测试 fixture 显式注册）。"""
    return BackendProfile(
        name=FAKE_BACKEND,
        status=STATUS_EXPERIMENTAL,
        runtime_env='FAKE_BACKEND',
        dsn_env=None,
        sqlite_path_env=None,
        sqlite_path_env_aliases=(),
        env_defaults=MappingProxyType({}),
        capabilities=BackendCapabilities(
            isolation_mechanism='none',
            rls_force=False,
            tenant_context_fail_closed=False,
            transactions=True,
            savepoints=True,
            platform_default_readonly=False,
            advisory_lock=False,
            migration_ddl=True,
            backup_restore=True,
            health_check=True,
            test_isolation='temp_file',
        ),
        test_backend_env=ENV_TEST_BACKEND,
        test_dsn_env=None,
        test_dsn_env_aliases=(),
        test_dsn_suffix=None,
        test_schema_prefix=None,
        min_version=None,
        schema_snapshot_name=None,
        providers=MappingProxyType({
            'dialect_strategy': 'meta.tests.fake_backend_plugin:create_dialect_provider',
            'schema_ddl': 'meta.tests.fake_backend_plugin:create_schema_ddl_provider',
            'migration': 'meta.tests.fake_backend_plugin:create_migration_provider',
            'isolation': 'meta.tests.fake_backend_plugin:create_isolation_provider',
            'ops': 'meta.tests.fake_backend_plugin:create_ops_provider',
            'runtime': 'meta.tests.fake_backend_plugin:create_runtime_provider',
            'test': 'meta.tests.fake_test_provider:create_provider',
        }),
        dialects=(FAKE_BACKEND,),
        env_constants=MappingProxyType({}),
        capability_notes=MappingProxyType({
            'missing_capabilities': (
                '无 RLS（rls_force=False / tenant_context_fail_closed=False）；'
                '实验性测试后端，禁止标记 supported'
            ),
            'isolation_mechanism': 'none（仅测试隔离，不支持生产租户隔离）',
            'advisory_lock': '不支持 advisory lock',
        }),
    )


def build_dry_run_plan(provider: Optional[MigrationProvider] = None) -> Dict[str, Any]:
    """迁移 provider 的最小 dry-run 计划（供契约测试断言，不执行 DDL）。"""
    p = provider or create_migration_provider()
    return {
        'dry_run': True,
        'baseline': p.baseline_migration_name(),
        'migrations_table': p.migrations_table(),
        'compat_patterns': tuple(p.compat_patterns()),
        'lock': p.lock_config(),
    }
