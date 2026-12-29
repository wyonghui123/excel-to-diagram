# -*- coding: utf-8 -*-
"""SQLite 后端 profile（退役过渡期，WP2.3）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP2.3

职责:
- 声明 SQLite profile（status=retired、无 RLS、row_filter_app_only）；
- 迁入 SQLite 路径/env 常量与专有词元；
- 声明 6 类 provider 引用与缺项说明（不得冒充 supported）。

边界:
- 本模块不得 import 任何 PG 专有模块（``meta.core.pg_rls``/``pg_ops`` 等）。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from meta.core.backend_contracts import (
    BACKEND_SQLITE,
    ENV_RUNTIME_BACKEND,
    ENV_RUNTIME_SQLITE_PATH,
    ENV_RUNTIME_SQLITE_PATH_ALIASES,
    ENV_TEST_BACKEND,
    STATUS_RETIRED,
    BackendCapabilities,
    BackendProfile,
)

__all__ = [
    'ENV_RUNTIME_SQLITE_DIR',
    'SQLITE_AUTOINCREMENT_TOKEN',
    'create_adapter',
    'PROFILE',
]

# 应用库目录重定位 env（db_path.py 消费；WP8 收口）
ENV_RUNTIME_SQLITE_DIR = 'SQLITE_DB_DIR'

# SQLite 专有词元：供适配器 DDL 翻译 / 迁移兼容检查引用（字面量唯一登记处）
SQLITE_AUTOINCREMENT_TOKEN = 'AUTOINCREMENT'

ENV_CONSTANTS: Mapping[str, str] = MappingProxyType({
    'sqlite_path': ENV_RUNTIME_SQLITE_PATH,
    'sqlite_path_alias': ENV_RUNTIME_SQLITE_PATH_ALIASES[0],
    'sqlite_dir': ENV_RUNTIME_SQLITE_DIR,
    'autoincrement_token': SQLITE_AUTOINCREMENT_TOKEN,
})

PROFILE = BackendProfile(
    name=BACKEND_SQLITE,
    status=STATUS_RETIRED,  # 过渡期退役 profile（无 RLS，不得 supported，§3.11.1）
    runtime_env=ENV_RUNTIME_BACKEND,
    dsn_env=None,
    sqlite_path_env=ENV_RUNTIME_SQLITE_PATH,
    sqlite_path_env_aliases=ENV_RUNTIME_SQLITE_PATH_ALIASES,
    env_defaults=MappingProxyType({}),
    capabilities=BackendCapabilities(
        isolation_mechanism='row_filter_app_only',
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
    schema_snapshot_name='generated_schema.sql',
    test_forbidden_adapters=(),
    test_forbidden_drivers=(),
    providers=MappingProxyType({
        'dialect_strategy': 'meta.core.dialect_strategies.sqlite:create_provider',
        'schema_ddl': 'meta.core.schema_ddl.sqlite:create_provider',
        'migration': 'meta.core.migration_providers.sqlite:create_provider',
        'isolation': 'meta.core.isolation_providers.sqlite:create_provider',
        'ops': 'meta.core.ops_providers.sqlite_ops:create_provider',
        'runtime': 'meta.core.runtime_providers.sqlite:create_provider',
    }),
    dialects=('sqlite', 'sqlite3'),
    env_constants=ENV_CONSTANTS,
    capability_notes=MappingProxyType({
        'missing_capabilities': (
            '无 RLS（rls_force=False / tenant_context_fail_closed=False）；'
            '仅应用层行过滤，禁止标记 supported'
        ),
        'platform_default_readonly': '不支持平台默认只读策略',
        'advisory_lock': '不支持 advisory lock',
        'test_isolation': 'temp_file（每用例临时文件，无 schema 隔离）',
    }),
    display_name='SQLite',
)


def create_adapter(db_path=None):
    """SQLite 适配器工厂（懒加载 datasource，避免契约核心反向依赖）。"""
    from meta.core import datasource as _datasource

    if db_path is None:
        from meta.core.db_path import get_meta_db_path

        db_path = get_meta_db_path()
    return _datasource.get_data_source(BACKEND_SQLITE, database=db_path)
