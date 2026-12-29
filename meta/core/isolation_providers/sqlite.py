# -*- coding: utf-8 -*-
"""SQLite 隔离机制 provider（Phase 1.6 WP7.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP7.1

职责:
- 声明 SQLite 采用应用层行过滤（无 RLS / 无事务级 GUC）；
- 事务内租户绑定为 no-op（由应用层 tenant guard 负责）。

边界:
- 本模块不得 import 任何 PG 专有模块。
"""

from __future__ import annotations

from typing import Any, Optional

from meta.core.backend_contracts import BACKEND_SQLITE, get_profile
from meta.core.isolation_providers import IsolationProvider

__all__ = [
    'SqliteIsolationProvider',
    'create_provider',
]


class SqliteIsolationProvider(IsolationProvider):
    """SQLite 隔离：应用层行过滤，无事务级上下文绑定。"""

    backend = BACKEND_SQLITE

    def mechanism(self) -> str:
        return get_profile(BACKEND_SQLITE).capabilities.isolation_mechanism

    def bind_transaction_tenant(self, conn: Any, tenant_id: Any) -> None:
        return None

    def transaction_tenant_guc(self) -> Optional[str]:
        return None

    def required_rls(self) -> bool:
        return False

    def verify_context(self, conn: Any) -> bool:
        return True


_SINGLETON = SqliteIsolationProvider()


def create_provider() -> SqliteIsolationProvider:
    """profile provider 工厂（meta.core.isolation_providers.sqlite:create_provider）。"""
    return _SINGLETON
