# -*- coding: utf-8 -*-
"""兼容门面：转发 ``meta.core.ops_providers.pg_ops``（Phase 1.6 WP7.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP7.2

边界:
- 本模块只做 re-export，PG 运维实现已迁入 ``meta.core.ops_providers.pg_ops``；
- 兼容期至 Phase 5（到期删除，调用方改用 ``meta.core.db_ops`` 中性门面）；
- 保留 ``os`` 属性以兼容离线单测对平台判断的读取。
"""

from __future__ import annotations

import os  # noqa: F401 - 兼容测试读取 pg_ops.os.name

from meta.core.ops_providers.pg_ops import (
    MIN_PG_VERSION,
    PG_BASELINE_MIGRATION_NAME,
    PG_RLS_ARTIFACT_REL,
    PROJECT_ROOT,
    ROLE_APP,
    ROLE_MIGRATOR,
    ROLE_OPS,
    PgOpsProvider,
    _cli_main,
    create_provider,
    dispatch_backend,
    find_pg_binary,
    mask_dsn,
    pg_drop_database,
    pg_dump_backup,
    pg_health_checks,
    pg_restore_drill,
    pg_restore_to_database,
    pg_table_row_counts,
    pg_validate_backup,
    pg_verify_restore,
    resolve_ops_pg_dsn,
)

__all__ = [
    'MIN_PG_VERSION',
    'PG_BASELINE_MIGRATION_NAME',
    'PG_RLS_ARTIFACT_REL',
    'PROJECT_ROOT',
    'ROLE_APP',
    'ROLE_MIGRATOR',
    'ROLE_OPS',
    'PgOpsProvider',
    'create_provider',
    'mask_dsn',
    'resolve_ops_pg_dsn',
    'find_pg_binary',
    'pg_validate_backup',
    'pg_dump_backup',
    'pg_drop_database',
    'pg_restore_to_database',
    'pg_table_row_counts',
    'pg_verify_restore',
    'pg_restore_drill',
    'pg_health_checks',
    'dispatch_backend',
    '_cli_main',
]


if __name__ == '__main__':
    import sys

    sys.exit(_cli_main())
