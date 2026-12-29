# -*- coding: utf-8 -*-
"""隔离机制 provider 契约（Phase 1.6 WP7.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP7.1

职责:
- 定义 ``IsolationProvider`` 最小契约（隔离机制声明、事务租户绑定、GUC/上下文校验）；
- 后端专有实现放在 ``sqlite.py`` / ``pg.py``，由 profile providers ``isolation``
  槽位按需懒加载。

边界:
- 本模块不得 import 任何 PG 专有模块；
- PG 的 GUC 名唯一来自 ``meta.core.pg_rls.GUC_TENANT_ID``（由 ``pg.py`` 消费）。
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    'IsolationProvider',
]


class IsolationProvider:
    """隔离机制 provider 最小契约（默认无隔离/应用层模式）。"""

    backend: Optional[str] = None

    def mechanism(self) -> str:
        return 'none'

    def bind_transaction_tenant(self, conn: Any, tenant_id: Any) -> None:
        """在事务内绑定租户上下文；默认应用层上下文/no-op。"""
        return None

    def transaction_tenant_guc(self) -> Optional[str]:
        return None

    def required_rls(self) -> bool:
        return False

    def verify_context(self, conn: Any) -> bool:
        return True
