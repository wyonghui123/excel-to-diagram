# -*- coding: utf-8 -*-
"""SQLite 迁移策略 provider（Phase 1.6 WP6.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP6.1

职责:
- 声明 SQLite 迁移记录表 DDL、P1 列补齐字段与表级并发锁配置；
- 无基线装载（SQLite 历史迁移直接增量执行）、无 PG 兼容规则、无版本边界；
- 租户上下文非 PG GUC（返回 None）。

边界:
- 本模块不得 import 任何 PG 专有模块。
"""

from __future__ import annotations

from typing import Optional

from meta.core.backend_contracts import BACKEND_SQLITE
from meta.core.migration_providers import (
    P1_COLUMNS,
    MigrationLockConfig,
    MigrationProvider,
)

__all__ = [
    'SQLITE_MIGRATIONS_TABLE',
    'SqliteMigrationProvider',
    'create_provider',
]

SQLITE_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    migration_name VARCHAR(255) NOT NULL UNIQUE,
    executed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    checksum VARCHAR(64),
    executed_by VARCHAR(64),
    execution_time_ms INTEGER,
    backup_path VARCHAR(512),
    status VARCHAR(16) DEFAULT 'SUCCESS',
    error_message TEXT,
    environment VARCHAR(16)
);
"""


class SqliteMigrationProvider(MigrationProvider):
    """SQLite 迁移策略：表级迁移锁 + 历史增量迁移语义。"""

    backend = BACKEND_SQLITE

    def baseline_migration_name(self) -> str:
        return ''

    def migrations_table(self) -> str:
        return SQLITE_MIGRATIONS_TABLE

    def p1_columns(self):
        return P1_COLUMNS

    def lock_config(self) -> MigrationLockConfig:
        return MigrationLockConfig(mode='table')

    def tenant_guc_name(self) -> Optional[str]:
        return None


_SINGLETON = SqliteMigrationProvider()


def create_provider() -> SqliteMigrationProvider:
    """profile provider 工厂（meta.core.migration_providers.sqlite:create_provider）。"""
    return _SINGLETON
