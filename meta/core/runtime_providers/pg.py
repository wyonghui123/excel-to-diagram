# -*- coding: utf-8 -*-
"""PostgreSQL 运行时 provider（Phase 1.6 WP7.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP7.1

职责:
- 承载 PG 启动期迁移/RLS 基线前置检查与告警；
- 创建 ``PGHealthMonitor``；
- 声明 PG 不执行运行时隐式 DDL/种子（由元迁移器负责）。

边界:
- 本模块是 runtime_providers 中唯一允许 import PG 专有逻辑的子模块。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from meta.core.backend_contracts import BACKEND_PG
from meta.core.runtime_providers import RuntimeContext, RuntimeProvider

__all__ = [
    'PgRuntimeProvider',
    'create_provider',
]

logger = logging.getLogger(__name__)


class PgRuntimeProvider(RuntimeProvider):
    """PG 运行时：迁移/RLS 前置检查 + PGHealthMonitor。"""

    backend = BACKEND_PG
    label = 'pg'
    is_file_based = False
    supports_runtime_init = False
    passes_db_path_to_services = False

    def default_db_path(self) -> Optional[str]:
        return None

    def startup_preflight(self, ctx: RuntimeContext) -> None:
        from meta.core.migration_runner import preflight_pg_runtime
        from meta.core.db_health_monitor import PGHealthMonitor

        report = preflight_pg_runtime(ctx.data_source, strict=ctx.strict)
        logger.info(
            "[AppBuilder] PG preflight: baseline=%s rls=%s pending=%s",
            report.get("baseline_installed"), report.get("rls_status"),
            len(report.get("pending_migrations") or []),
        )
        snap = PGHealthMonitor(ctx.data_source).collect_snapshot()
        if snap.warnings:
            logger.warning("[AppBuilder] PG health warnings: %s", "; ".join(snap.warnings))

    def server_startup_checks(self, ctx: RuntimeContext) -> None:
        from meta.core.migration_runner import preflight_pg_runtime

        # 测试命名空间下 PG 模板种子由测试基建构建（可能含已知 legacy 依赖迁移未执行），
        # 仅告警不阻断应用启动；生产/部署路径保持 strict=True。
        report = preflight_pg_runtime(ctx.data_source, strict=ctx.strict)
        logger.info(
            "[PREFLIGHT][PG] backend=%s baseline_installed=%s rls_status=%s pending=%d",
            ctx.backend, report.get('baseline_installed'),
            report.get('rls_status'), len(report.get('pending_migrations') or []),
        )

    def post_startup(self, ctx: RuntimeContext) -> None:
        logger.info(
            "[PG] 跳过运行时菜单/任务/区划种子与隐式 DDL（由迁移/基线装载负责）"
        )

    def create_health_monitor(self, ctx: RuntimeContext) -> Any:
        from meta.core.db_health_monitor import PGHealthMonitor

        return PGHealthMonitor(ctx.data_source, thresholds=ctx.thresholds)

    def handles_connection_string(self, value: Any) -> bool:
        return str(value).startswith(("postgresql://", "postgres://"))


_SINGLETON = PgRuntimeProvider()


def create_provider() -> PgRuntimeProvider:
    """profile provider 工厂（meta.core.runtime_providers.pg:create_provider）。"""
    return _SINGLETON
