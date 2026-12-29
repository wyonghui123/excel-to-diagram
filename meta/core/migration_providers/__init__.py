# -*- coding: utf-8 -*-
"""迁移策略 provider 契约与中性公共逻辑（Phase 1.6 WP6.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.2
      ``MigrationProvider`` / WP6.1 / WP6.3

职责:
- 定义 ``MigrationLockConfig``（锁模式/键/超时 env 名与默认值）与
  ``MigrationProvider`` 最小契约；
- 承载 SQLite/PG 共用的迁移表列定义、锁表 DDL 与 SQL 语句切分 helper；
- 保持惰性加载入口：不静态 import 后端专有子模块，由
  ``resolve_provider(backend, 'migration')`` 按需解析。

边界:
- 通用契约不得 import 任何 PG 专有模块（``meta.core.pg_rls`` 等）；
- 后端专有基线路径/迁移表/兼容规则/版本边界由 ``sqlite.py``/``pg.py`` 持有。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from meta.core.backend_contracts import ForbiddenSqlPattern

__all__ = [
    'MIGRATION_LOCK_TABLE',
    'MigrationLockConfig',
    'MigrationProvider',
    'P1_COLUMNS',
    'split_sql_statements',
]

# schema_migrations 表 P1 增强字段（历史库补齐用）
P1_COLUMNS: Tuple[Tuple[str, str], ...] = (
    ("executed_by", "VARCHAR(64)"),
    ("execution_time_ms", "INTEGER"),
    ("backup_path", "VARCHAR(512)"),
    ("status", "VARCHAR(16) DEFAULT 'SUCCESS'"),
    ("error_message", "TEXT"),
    ("environment", "VARCHAR(16)"),
)

# 多实例并发协调锁表（两后端共用的中性 DDL）
MIGRATION_LOCK_TABLE = """
CREATE TABLE IF NOT EXISTS migration_lock (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    locked_by VARCHAR(64),
    locked_at TIMESTAMP,
    heartbeat_at TIMESTAMP
);
"""


@dataclass(frozen=True)
class MigrationLockConfig:
    """迁移并发锁与超时配置（由 profile provider 声明，消费方只读）。"""

    mode: str = 'table'
    lock_key: Optional[int] = None
    lock_timeout_env: Optional[str] = None
    lock_timeout_default_ms: int = 0
    ddl_lock_timeout_env: Optional[str] = None
    ddl_lock_timeout_default_ms: int = 0
    statement_timeout_env: Optional[str] = None
    statement_timeout_default_ms: int = 0

    @property
    def advisory_lock_key(self) -> Optional[int]:
        return self.lock_key

    @property
    def lock_timeout_ms_default(self) -> int:
        return self.lock_timeout_default_ms

    @property
    def ddl_lock_timeout_ms_default(self) -> int:
        return self.ddl_lock_timeout_default_ms

    @property
    def statement_timeout_ms_default(self) -> int:
        return self.statement_timeout_default_ms


class MigrationProvider:
    """迁移策略 provider 最小契约（默认行为等价 SQLite 中性口径）。"""

    backend: Optional[str] = None

    # -- 基线 ------------------------------------------------------------
    def baseline_paths(self) -> Tuple[Path, ...]:
        return ()

    def baseline_migration_name(self) -> str:
        return ''

    def baseline_schema_relpath(self) -> str:
        return ''

    def baseline_rls_relpath(self) -> str:
        return ''

    def apply_baseline(
        self,
        conn: Any = None,
        schema_path: Optional[str] = None,
        rls_path: Optional[str] = None,
        execute_statement: Optional[Callable[[str, Path, int], None]] = None,
        root: Optional[Any] = None,
    ) -> None:
        """装载后端基线（默认 no-op；PG 覆盖为按序执行 SQL 文件）。"""
        return None

    # -- 迁移记录表 / 锁 --------------------------------------------------
    def migrations_table(self) -> str:
        raise NotImplementedError

    def lock_table(self) -> str:
        return MIGRATION_LOCK_TABLE

    def p1_columns(self) -> Tuple[Tuple[str, str], ...]:
        return P1_COLUMNS

    def migrations_table_ddl(self) -> str:
        return self.migrations_table()

    def lock_table_ddl(self) -> str:
        return self.lock_table()

    def lock_config(self) -> MigrationLockConfig:
        return MigrationLockConfig()

    # -- 兼容规则 / 版本边界 ---------------------------------------------
    def compat_patterns(self) -> Tuple[ForbiddenSqlPattern, ...]:
        return ()

    def legacy_max_version(self) -> Optional[int]:
        return None

    def new_migration_min_version(self) -> Optional[int]:
        return None

    # -- 租户上下文 -------------------------------------------------------
    def tenant_guc_name(self) -> Optional[str]:
        return None


def split_sql_statements(sql_content: str) -> List[str]:
    """将 SQL 文件内容按行尾分号切分为独立语句（忽略纯注释行）。"""
    statements: List[str] = []
    current_statement: List[str] = []

    for line in (sql_content or '').split('\n'):
        line = line.strip()
        if line.startswith('--'):
            continue
        current_statement.append(line)
        if line.endswith(';'):
            stmt = '\n'.join(current_statement)
            if stmt.strip():
                statements.append(stmt)
            current_statement = []
    if current_statement:
        stmt = '\n'.join(current_statement)
        if stmt.strip():
            statements.append(stmt)
    return statements
