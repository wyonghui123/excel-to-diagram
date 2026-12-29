# -*- coding: utf-8 -*-
"""PostgreSQL 隔离机制 provider（Phase 1.6 WP7.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP7.1

职责:
- 声明 PG 使用 RLS + 事务级 GUC（``set_config(..., true)``）；
- GUC 名唯一来自 ``meta.core.pg_rls.GUC_TENANT_ID``；
- 校验当前事务租户上下文非空。

边界:
- 本模块是 isolation_providers 中唯一允许 import ``meta.core.pg_rls`` 的子模块。
"""

from __future__ import annotations

from typing import Any, Optional

from meta.core.backend_contracts import BACKEND_PG, get_profile
from meta.core.isolation_providers import IsolationProvider
from meta.core.pg_rls import GUC_TENANT_ID

__all__ = [
    'PG_TENANT_GUC',
    'PgIsolationProvider',
    'create_provider',
]

PG_TENANT_GUC = GUC_TENANT_ID


class PgIsolationProvider(IsolationProvider):
    """PG 隔离：RLS + 事务级 app.tenant_id GUC。"""

    backend = BACKEND_PG

    def mechanism(self) -> str:
        return get_profile(BACKEND_PG).capabilities.isolation_mechanism

    def bind_transaction_tenant(self, conn: Any, tenant_id: Any) -> None:
        guc = self.transaction_tenant_guc()
        sql = "SELECT set_config(%s, %s, true)"
        runner = getattr(conn, 'execute', None)
        if callable(runner):
            runner(sql, (guc, str(tenant_id)))
            return
        cursor = conn.cursor()
        try:
            cursor.execute(sql, (guc, str(tenant_id)))
        finally:
            close = getattr(cursor, 'close', None)
            if callable(close):
                close()

    def transaction_tenant_guc(self) -> Optional[str]:
        return PG_TENANT_GUC

    def required_rls(self) -> bool:
        return True

    def verify_context(self, conn: Any) -> bool:
        guc = self.transaction_tenant_guc()
        sql = "SELECT current_setting(%s, true)"
        runner = getattr(conn, 'execute', None)
        if callable(runner):
            row = runner(sql, (guc,)).fetchone()
        else:
            cursor = conn.cursor()
            try:
                cursor.execute(sql, (guc,))
                row = cursor.fetchone()
            finally:
                close = getattr(cursor, 'close', None)
                if callable(close):
                    close()
        if not row:
            return False
        value = row[0] if isinstance(row, (tuple, list)) else row
        return value is not None and str(value).strip() != ''


_SINGLETON = PgIsolationProvider()


def create_provider() -> PgIsolationProvider:
    """profile provider 工厂（meta.core.isolation_providers.pg:create_provider）。"""
    return _SINGLETON
