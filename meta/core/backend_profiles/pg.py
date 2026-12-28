# -*- coding: utf-8 -*-
"""PostgreSQL 后端 profile 与 PG 专有 env/DSN/槽位常量（WP2.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP2.2

职责:
- 声明 PG profile（status=supported、RLS 能力位、6 类 provider 引用）；
- 迁入 PG env 常量、角色 DSN 映射、测试 DSN 守卫与槽位隔离函数；
- 仅本模块与 PG provider 允许 import ``meta.core.pg_rls``。

边界:
- 通用契约（注册表/异常/能力位）在 ``meta.core.backend_contracts``；
- 本模块不得被通用核心反向 import，只能由 ``backend_profiles`` 包懒加载。
"""

from __future__ import annotations

import importlib
import os
import re
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import unquote, urlsplit

from meta.core.backend_contracts import (
    BACKEND_PG,
    ENV_RUNTIME_BACKEND,
    ENV_TEST_BACKEND,
    ENV_TENANT_GUARD_STRICT,
    ENV_TENANT_REQUIRE_CONTEXT,
    ENV_TENANT_SQL_REWRITE,
    STATUS_SUPPORTED,
    BackendCapabilities,
    BackendProfile,
)
from meta.core.pg_rls import (
    GUC_TENANT_ID,
    MIN_PG_VERSION,
    ROLE_APP,
    ROLE_MIGRATOR,
    ROLE_OPS,
)

_contracts = importlib.import_module('meta.core.backend_contracts')

__all__ = [
    'ENV_RUNTIME_PG_DSN',
    'ENV_RUNTIME_PG_ROLE_DSNS',
    'ENV_TEST_PG_DSN',
    'ENV_TEST_PG_DSN_ALIASES',
    'ENV_TEST_PG_COMPAT',
    'ENV_TEST_PG_DSN_ALLOW_NON_TEST',
    'ENV_TEST_PG_STATEMENT_TIMEOUT_MS',
    'ENV_TEST_PG_SCHEMA_TTL_HOURS',
    'ENV_TEST_PG_APP_NAME',
    'DEFAULT_TEST_COMPAT',
    'DEFAULT_PG_STATEMENT_TIMEOUT_MS',
    'DEFAULT_PG_SCHEMA_TTL_HOURS',
    'DEFAULT_PG_APP_NAME',
    'PG_INCOMPATIBLE_SQL_PATTERNS',
    'TEST_COMPAT_OBJECTS',
    'ROLE_APP',
    'ROLE_MIGRATOR',
    'ROLE_OPS',
    'PG_BASELINE_MIGRATION_NAME',
    'PG_BASELINE_SCHEMA_PATH',
    'PG_BASELINE_RLS_PATH',
    'PG_RLS_ARTIFACT_REL',
    'PG_MIGRATION_ADVISORY_LOCK_KEY',
    'PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT',
    'PG_MIGRATION_DDL_LOCK_TIMEOUT_MS_DEFAULT',
    'PG_MIGRATION_STATEMENT_TIMEOUT_MS_DEFAULT',
    'ENV_PG_MIGRATION_LOCK_TIMEOUT_MS',
    'ENV_PG_MIGRATION_DDL_LOCK_TIMEOUT_MS',
    'ENV_PG_MIGRATION_STATEMENT_TIMEOUT_MS',
    'pg_profile_defaults',
    'test_compat_enabled',
    'parse_dsn',
    'validate_runtime_pg_dsn',
    'validate_test_dsn',
    'pg_slot_schema_prefix',
    'pg_slot_application_name',
    'pg_slot_isolation',
    'create_adapter',
    'PROFILE',
]

# ---------------------------------------------------------------------------
# PG 环境变量命名空间（运行时 / 测试 / 槽位）
# ---------------------------------------------------------------------------

ENV_RUNTIME_PG_DSN = 'PG_DSN'

# PG 三角色专用 DSN 环境变量（部署/迁移/运维专用通道，与运行时 PG_DSN 分离）
ENV_RUNTIME_PG_ROLE_DSNS: Mapping[str, str] = MappingProxyType({
    ROLE_MIGRATOR: 'META_MIGRATOR_DSN',
    ROLE_APP: 'META_APP_DSN',
    ROLE_OPS: 'META_OPS_DSN',
})

ENV_TEST_PG_DSN = 'PG_TEST_DSN'
ENV_TEST_PG_DSN_ALIASES = ('TEST_PG_DSN',)
ENV_TEST_PG_COMPAT = 'PG_TEST_COMPAT'
ENV_TEST_PG_DSN_ALLOW_NON_TEST = 'PG_TEST_DSN_ALLOW_NON_TEST'
ENV_TEST_PG_STATEMENT_TIMEOUT_MS = 'PG_TEST_STATEMENT_TIMEOUT_MS'
ENV_TEST_PG_SCHEMA_TTL_HOURS = 'PG_TEST_SCHEMA_TTL_HOURS'
ENV_TEST_PG_APP_NAME = 'PG_TEST_APP_NAME'

# 兼容对象默认开启（过渡期宽松模式）；Phase 4 strict 门禁设为 0
DEFAULT_TEST_COMPAT = True
DEFAULT_PG_STATEMENT_TIMEOUT_MS = 15000
DEFAULT_PG_SCHEMA_TTL_HOURS = 6
DEFAULT_PG_APP_NAME = 'meta-test'

# libpq 环境变量名（PG 专有；消费方经 profile.env_constants 读取）
ENV_PGAPPNAME = 'PGAPPNAME'
ENV_PGDATABASE = 'PGDATABASE'
ENV_PGHOST = 'PGHOST'
ENV_PGPORT = 'PGPORT'
ENV_PGUSER = 'PGUSER'
ENV_PGPASSWORD = 'PGPASSWORD'
ENV_PG_APP_NAME = 'PG_APP_NAME'

DEFAULT_PG_DATABASE = 'meta'
DEFAULT_PG_HOST = 'localhost'
DEFAULT_PG_PORT = '5432'
DEFAULT_PG_USER = 'postgres'
DEFAULT_PG_PASSWORD = ''
DEFAULT_PG_APPLICATION_NAME = 'meta-app'

# 迁移/基线/RLS 生成物常量（WP2.5：migration_runner / pg_ops 经 profile 只读消费）
PG_BASELINE_MIGRATION_NAME = '__pg_baseline__'
PG_BASELINE_SCHEMA_PATH = 'meta/schemas/generated_schema_pg.sql'
PG_BASELINE_RLS_PATH = 'meta/schemas/generated_rls.sql'
PG_RLS_ARTIFACT_REL = 'meta/schemas/generated_rls.sql'
PG_MIGRATION_ADVISORY_LOCK_KEY = 0x4D4554415F4D4947  # 'META_MIG'
PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT = 60000
PG_MIGRATION_DDL_LOCK_TIMEOUT_MS_DEFAULT = 5000
PG_MIGRATION_STATEMENT_TIMEOUT_MS_DEFAULT = 300000
ENV_PG_MIGRATION_LOCK_TIMEOUT_MS = 'PG_MIGRATION_LOCK_TIMEOUT_MS'
ENV_PG_MIGRATION_DDL_LOCK_TIMEOUT_MS = 'PG_MIGRATION_DDL_LOCK_TIMEOUT_MS'
ENV_PG_MIGRATION_STATEMENT_TIMEOUT_MS = 'PG_MIGRATION_STATEMENT_TIMEOUT_MS'

# 新迁移 PG 兼容检查：命中任一项即拒绝执行（migration_runner 消费）
PG_INCOMPATIBLE_SQL_PATTERNS: Tuple[Tuple[Any, str], ...] = (
    (re.compile(r"\bAUTOINCREMENT\b", re.I), "AUTOINCREMENT"),
    (re.compile(r"\bPRAGMA\b", re.I), "PRAGMA"),
    (re.compile(r"\bsqlite_master\b", re.I), "sqlite_master"),
    (re.compile(r"\bINSERT\s+OR\s+(?:REPLACE|IGNORE)\b", re.I), "INSERT OR REPLACE/IGNORE"),
    (re.compile(r"\bdatetime\s*\(\s*['\"]now['\"]", re.I), "datetime('now')"),
    (re.compile(r"\bstrftime\s*\(", re.I), "strftime()"),
    # [P1-7] PgBouncer transaction pooling 契约：新迁移禁止会话级 SET / advisory lock
    (re.compile(r"^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)", re.I | re.M),
     "session-level SET (use SET LOCAL)"),
    (re.compile(r"\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(", re.I),
     "session-level pg_advisory_lock() (use pg_advisory_xact_lock)"),
)

# PG 测试 schema 兼容对象：让仅适配 SQLite 的历史服务 SQL 能在 PG 上跑通。
# 生产 PG 化在 Phase 2/4 收敛；PG_TEST_COMPAT=0 时关闭（strict 模式）。
TEST_COMPAT_OBJECTS: Tuple[Dict[str, str], ...] = (
    {
        'name': 'sqlite_master',
        'backend': BACKEND_PG,
        'kind': 'view',
        'statement': (
            "CREATE OR REPLACE VIEW sqlite_master AS "
            "SELECT CASE c.relkind "
            "WHEN 'r' THEN 'table' WHEN 'p' THEN 'table' "
            "WHEN 'v' THEN 'view' WHEN 'm' THEN 'view' "
            "WHEN 'i' THEN 'index' WHEN 'S' THEN 'trigger' END AS type, "
            "c.relname AS name, "
            "COALESCE(tc.relname, c.relname) AS tbl_name, "
            "c.relname AS rootpage, "
            "CASE WHEN c.relkind IN ('v','m') THEN pg_get_viewdef(c.oid) ELSE NULL END AS sql "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_index ix ON ix.indexrelid = c.oid "
            "LEFT JOIN pg_class tc ON tc.oid = ix.indrelid "
            "WHERE n.nspname = current_schema() "
            "AND c.relkind IN ('r','p','v','m','i') "
            "AND c.relname <> 'sqlite_master'"
        ),
        'reason': '历史服务 SQL 查询 sqlite_master 获取表/视图清单',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4（PG_TEST_COMPAT 兼容对象收敛后移除）',
    },
    {
        'name': 'json_valid',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_valid(t text) RETURNS boolean AS $jv$ "
            "BEGIN IF t IS NULL THEN RETURN NULL; END IF; "
            "BEGIN PERFORM t::json; RETURN TRUE; "
            "EXCEPTION WHEN others THEN RETURN FALSE; END; END $jv$ LANGUAGE plpgsql"
        ),
        'reason': 'SQLite json_valid() 校验 JSON 文本',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4（PG_TEST_COMPAT 兼容对象收敛后移除）',
    },
    {
        'name': 'round(double precision, integer)',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION round(double precision, integer) "
            "RETURNS double precision AS $rd$ "
            "SELECT round($1::numeric, $2)::double precision $rd$ LANGUAGE sql IMMUTABLE"
        ),
        'reason': 'SQLite round(REAL, n) 在 PG 需显式 numeric 重载',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4（PG_TEST_COMPAT 兼容对象收敛后移除）',
    },
    {
        'name': 'json_extract',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_extract(t text, path text) RETURNS text AS $je$ "
            "DECLARE v jsonb; p text; BEGIN "
            "IF t IS NULL OR path IS NULL THEN RETURN NULL; END IF; "
            "BEGIN v := t::jsonb; EXCEPTION WHEN others THEN RETURN NULL; END; "
            "IF path = '$' THEN RETURN t; END IF; "
            "p := regexp_replace(path, '^\\$\\.', ''); "
            "RETURN v #>> string_to_array(p, '.'); "
            "EXCEPTION WHEN others THEN RETURN NULL; END $je$ LANGUAGE plpgsql IMMUTABLE"
        ),
        'reason': 'SQLite json_extract(text, path) 在 PG 无同名函数',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4（PG_TEST_COMPAT 兼容对象收敛后移除）',
    },
    {
        'name': 'json_extract(jsonb)',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_extract(t jsonb, path text) RETURNS text AS $jeb$ "
            "DECLARE p text; BEGIN "
            "IF t IS NULL OR path IS NULL THEN RETURN NULL; END IF; "
            "IF path = '$' THEN RETURN t::text; END IF; "
            "p := regexp_replace(path, '^\\$\\.', ''); "
            "RETURN t #>> string_to_array(p, '.'); "
            "EXCEPTION WHEN others THEN RETURN NULL; END $jeb$ LANGUAGE plpgsql IMMUTABLE"
        ),
        'reason': 'PG jsonb 列调用 json_extract(jsonb, path) 需重载',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4（PG_TEST_COMPAT 兼容对象收敛后移除）',
    },
    {
        'name': 'json_valid(jsonb)',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_valid(t jsonb) RETURNS boolean AS $jvb$ "
            "BEGIN IF t IS NULL THEN RETURN NULL; END IF; RETURN TRUE; END $jvb$ LANGUAGE plpgsql IMMUTABLE"
        ),
        'reason': 'PG jsonb 列调用 json_valid(jsonb) 需重载',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4（PG_TEST_COMPAT 兼容对象收敛后移除）',
    },
)

# 该 profile 声明的 env 名/默认值/角色映射（只读消费，替代散落字面量）
ENV_CONSTANTS: Mapping[str, str] = MappingProxyType({
    'runtime_dsn': ENV_RUNTIME_PG_DSN,
    'role_dsn:' + ROLE_MIGRATOR: ENV_RUNTIME_PG_ROLE_DSNS[ROLE_MIGRATOR],
    'role_dsn:' + ROLE_APP: ENV_RUNTIME_PG_ROLE_DSNS[ROLE_APP],
    'role_dsn:' + ROLE_OPS: ENV_RUNTIME_PG_ROLE_DSNS[ROLE_OPS],
    'test_dsn': ENV_TEST_PG_DSN,
    'test_dsn_alias': ENV_TEST_PG_DSN_ALIASES[0],
    'test_compat': ENV_TEST_PG_COMPAT,
    'test_dsn_allow_non_test': ENV_TEST_PG_DSN_ALLOW_NON_TEST,
    'test_statement_timeout_ms': ENV_TEST_PG_STATEMENT_TIMEOUT_MS,
    'test_schema_ttl_hours': ENV_TEST_PG_SCHEMA_TTL_HOURS,
    'test_app_name': ENV_TEST_PG_APP_NAME,
    'default_test_compat': '1',
    'default_statement_timeout_ms': str(DEFAULT_PG_STATEMENT_TIMEOUT_MS),
    'default_schema_ttl_hours': str(DEFAULT_PG_SCHEMA_TTL_HOURS),
    'default_app_name': DEFAULT_PG_APP_NAME,
    'pgappname': ENV_PGAPPNAME,
    'pgdatabase': ENV_PGDATABASE,
    'pghost': ENV_PGHOST,
    'pgport': ENV_PGPORT,
    'pguser': ENV_PGUSER,
    'pgpassword': ENV_PGPASSWORD,
    'pg_app_name': ENV_PG_APP_NAME,
    'tenant_guc': GUC_TENANT_ID,
    'default_database': DEFAULT_PG_DATABASE,
    'default_host': DEFAULT_PG_HOST,
    'default_port': DEFAULT_PG_PORT,
    'default_user': DEFAULT_PG_USER,
    'default_password': DEFAULT_PG_PASSWORD,
    'default_application_name': DEFAULT_PG_APPLICATION_NAME,
    'role_app': ROLE_APP,
    'role_migrator': ROLE_MIGRATOR,
    'role_ops': ROLE_OPS,
    'baseline_migration_name': PG_BASELINE_MIGRATION_NAME,
    'baseline_schema_path': PG_BASELINE_SCHEMA_PATH,
    'baseline_rls_path': PG_BASELINE_RLS_PATH,
    'rls_artifact_rel': PG_RLS_ARTIFACT_REL,
    'migration_advisory_lock_key': str(PG_MIGRATION_ADVISORY_LOCK_KEY),
    'migration_lock_timeout_ms_default': str(PG_MIGRATION_LOCK_TIMEOUT_MS_DEFAULT),
    'migration_ddl_lock_timeout_ms_default': str(PG_MIGRATION_DDL_LOCK_TIMEOUT_MS_DEFAULT),
    'migration_statement_timeout_ms_default': str(PG_MIGRATION_STATEMENT_TIMEOUT_MS_DEFAULT),
    'migration_lock_timeout_env': ENV_PG_MIGRATION_LOCK_TIMEOUT_MS,
    'migration_ddl_lock_timeout_env': ENV_PG_MIGRATION_DDL_LOCK_TIMEOUT_MS,
    'migration_statement_timeout_env': ENV_PG_MIGRATION_STATEMENT_TIMEOUT_MS,
})

PROFILE = BackendProfile(
    name=BACKEND_PG,
    status=STATUS_SUPPORTED,
    runtime_env=ENV_RUNTIME_BACKEND,
    dsn_env=ENV_RUNTIME_PG_DSN,
    sqlite_path_env=None,
    sqlite_path_env_aliases=(),
    # 由 pg_rls.PG_PROFILE_DEFAULTS 派生别名消费（§3.10 #9 唯一声明处）
    env_defaults=MappingProxyType({
        ENV_TENANT_REQUIRE_CONTEXT: '1',
        # [2026-12-23 hardening WP1] RLS 未落地前不得把改写设为 off（空档）；
        # 至少 shadow 采集，应用层守卫严格模式兜底。
        ENV_TENANT_SQL_REWRITE: 'shadow',
        ENV_TENANT_GUARD_STRICT: '1',
    }),
    capabilities=BackendCapabilities(
        isolation_mechanism='rls',
        rls_force=True,
        tenant_context_fail_closed=True,
        transactions=True,
        savepoints=True,
        platform_default_readonly=True,
        advisory_lock=True,
        migration_ddl=True,
        backup_restore=True,
        health_check=True,
        test_isolation='schema',
    ),
    test_backend_env=ENV_TEST_BACKEND,
    test_dsn_env=ENV_TEST_PG_DSN,
    test_dsn_env_aliases=ENV_TEST_PG_DSN_ALIASES,
    test_dsn_suffix='_test',
    test_schema_prefix='t_',
    min_version=MIN_PG_VERSION,
    schema_snapshot_name='generated_schema_pg.sql',
    test_forbidden_adapters=('SQLiteAdapter',),
    test_forbidden_drivers=('sqlite3',),
    providers=MappingProxyType({
        'dialect_strategy': 'meta.core.dialect_strategies.pg:create_provider',
        'schema_ddl': 'meta.core.schema_ddl.pg:create_provider',
        'migration': 'meta.core.migration_providers.pg:create_provider',
        'isolation': 'meta.core.isolation_providers.pg:create_provider',
        'ops': 'meta.core.ops_providers.pg_ops:create_provider',
        'runtime': 'meta.core.runtime_providers.pg:create_provider',
    }),
    dialects=('postgresql', 'postgres', 'pg'),
    env_constants=ENV_CONSTANTS,
    capability_notes=MappingProxyType({
        'rls': 'RLS FORCE + 事务级 GUC app.tenant_id；fail-closed',
        'isolation': '每用例 schema（t_ / t_slotN_）+ 种子模板克隆',
        'pools': 'PgBouncer transaction pooling：禁止会话级 SET / advisory lock',
    }),
)


def create_adapter(db_path=None):
    """PG 适配器工厂：强制校验运行时 PG_DSN，连接失败 fail-closed 并清理缓存。"""
    from meta.core import datasource as _datasource

    info = validate_runtime_pg_dsn()
    data_source = _datasource.get_data_source(
        _datasource.DataSourceType.POSTGRESQL.value,
        database=info['database'],
        dsn=info['dsn'],
    )
    if not getattr(data_source, 'is_connected', False):
        try:
            data_source.disconnect()
        except Exception:  # noqa: BLE001 - 清理失败的断连实例
            pass
        _datasource.evict_cached_data_source(
            _datasource.DataSourceType.POSTGRESQL.value,
            info['database'],
            expected=data_source,
        )
        raise _contracts.BackendConfigError(
            'DB_BACKEND=pg 连接失败：请检查 PG_DSN、网络可达性与最低版本要求 '
            '(database=%s)' % info['database']
        )
    return data_source


def pg_profile_defaults() -> Dict[str, str]:
    """返回 pg profile 的环境变量默认值拷贝（PG_PROFILE_DEFAULTS 的派生源）。"""
    return dict(_contracts.BACKEND_PROFILES[BACKEND_PG].env_defaults)


def test_compat_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """PG 测试兼容对象开关；默认开启，PG_TEST_COMPAT=0/false/off 关闭（strict）。"""
    environ = os.environ if env is None else env
    raw = environ.get(ENV_TEST_PG_COMPAT)
    if raw is None or not str(raw).strip():
        return DEFAULT_TEST_COMPAT
    return str(raw).strip().lower() not in ('0', 'false', 'off', 'no')


def parse_dsn(dsn: str) -> Dict[str, Any]:
    """解析 PostgreSQL DSN；要求 postgresql:// 或 postgres:// 且含库名。"""
    if not dsn or not str(dsn).strip():
        raise _contracts.BackendConfigError('PG DSN 不能为空')
    text = str(dsn).strip()
    parts = urlsplit(text)
    if parts.scheme not in ('postgresql', 'postgres'):
        raise _contracts.BackendConfigError(
            'PG DSN 必须以 postgresql:// 或 postgres:// 开头，收到: %r'
            % (parts.scheme,)
        )
    database = (parts.path or '').lstrip('/')
    if '/' in database:
        database = database.split('/', 1)[0]
    if not database:
        raise _contracts.BackendConfigError(
            'PG DSN 缺少数据库名: %s' % _mask_dsn(text)
        )
    return {
        'dsn': text,
        'scheme': parts.scheme,
        'host': parts.hostname or '127.0.0.1',
        'port': parts.port or 5432,
        'user': unquote(parts.username or 'postgres'),
        'password': unquote(parts.password or ''),
        'database': unquote(database),
    }


def _mask_dsn(dsn: str) -> str:
    """隐藏 DSN 中的密码，供错误信息/日志使用。"""
    try:
        parts = urlsplit(dsn)
        if parts.password:
            netloc = parts.netloc.replace(':' + parts.password, ':***', 1)
            return parts._replace(netloc=netloc).geturl()
    except Exception:  # noqa: BLE001 - 仅用于脱敏展示
        pass
    return dsn


def validate_runtime_pg_dsn(dsn: Optional[str] = None,
                            env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """运行时 PG_DSN 校验（仅结构校验，不限制库名后缀）。"""
    environ = os.environ if env is None else env
    value = dsn if dsn is not None else environ.get(ENV_RUNTIME_PG_DSN)
    if not value or not str(value).strip():
        raise _contracts.BackendConfigError(
            'DB_BACKEND=pg 需要 %s（例如 postgresql://meta_app@host:5432/meta）'
            % ENV_RUNTIME_PG_DSN
        )
    return parse_dsn(value)


def validate_test_dsn(dsn: Optional[str] = None,
                      env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """测试 PG_TEST_DSN 守卫：库名必须以 ``_test`` 结尾。

    逃生口：``PG_TEST_DSN_ALLOW_NON_TEST=1``（显著标记并警告，仍拒绝非 PostgreSQL DSN）。
    返回值附带 ``non_test_acknowledged`` 标记，入口据此打印显著横幅。
    """
    environ = os.environ if env is None else env
    value = dsn
    if value is None:
        value = environ.get(ENV_TEST_PG_DSN)
        if not value:
            for alias in ENV_TEST_PG_DSN_ALIASES:
                value = environ.get(alias)
                if value:
                    break
    if not value or not str(value).strip():
        raise _contracts.BackendConfigError(
            'TEST_DB_BACKEND=pg 需要 %s（例如 '
            'postgresql://meta_migrator@127.0.0.1:5432/meta_test）' % ENV_TEST_PG_DSN
        )
    info = parse_dsn(value)
    database = info['database']
    suffix = _contracts.BACKEND_PROFILES[BACKEND_PG].test_dsn_suffix or '_test'
    non_test_acknowledged = False
    if not database.lower().endswith(suffix):
        allow = str(environ.get(ENV_TEST_PG_DSN_ALLOW_NON_TEST) or '').strip() == '1'
        if not allow:
            raise _contracts.BackendConfigError(
                '测试 DSN 库名 %r 必须以 %r 结尾，拒绝在非测试库运行 PG 测试'
                '（确需临时覆盖请设 %s=1 并确认该库可丢弃）'
                % (database, suffix, ENV_TEST_PG_DSN_ALLOW_NON_TEST)
            )
        non_test_acknowledged = True
    info['non_test_acknowledged'] = non_test_acknowledged
    return info


def pg_slot_schema_prefix(slot: Optional[int] = None,
                          env: Optional[Mapping[str, str]] = None) -> str:
    """PG 测试 schema 前缀：slot0 = 't_'，slotN = 't_slotN_'。"""
    value = _contracts.resolve_slot_id(env) if slot is None else slot
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _contracts.BackendConfigError('槽位编号必须是非负整数，收到: %r' % (value,))
    base = _contracts.BACKEND_PROFILES[BACKEND_PG].test_schema_prefix or 't_'
    if value == _contracts.DEFAULT_SLOT:
        return base
    stem = base.rstrip('_')
    return '%s_slot%d_' % (stem, value)


def pg_slot_application_name(slot: Optional[int] = None,
                             base: Optional[str] = None,
                             env: Optional[Mapping[str, str]] = None) -> str:
    """PG application_name 的槽位后缀（base-slotN）。"""
    environ = os.environ if env is None else env
    value = _contracts.resolve_slot_id(environ) if slot is None else slot
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _contracts.BackendConfigError('槽位编号必须是非负整数，收到: %r' % (value,))
    name_base = base or environ.get(ENV_TEST_PG_APP_NAME) or DEFAULT_PG_APP_NAME
    return ('%s-slot%d' % (name_base, value))[:52]


def pg_slot_isolation(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """返回槽位 PG 隔离信息（schema 前缀 / application_name / 测试库名）。

    测试库名仅取 DSN 的 database 字段，不含任何凭证，可直接写入注册表/日志。
    """
    environ = os.environ if env is None else env
    slot = _contracts.resolve_slot_id(environ)
    info: Dict[str, Any] = {
        'slot': slot,
        'schema_prefix': pg_slot_schema_prefix(slot),
        'application_name': pg_slot_application_name(slot, env=environ),
        'test_database': None,
    }
    dsn = environ.get(ENV_TEST_PG_DSN)
    if not dsn:
        for alias in ENV_TEST_PG_DSN_ALIASES:
            dsn = environ.get(alias)
            if dsn:
                break
    if dsn:
        try:
            info['test_database'] = parse_dsn(dsn)['database']
        except _contracts.BackendConfigError:
            info['test_database'] = None
    return info
