# -*- coding: utf-8 -*-
"""运行时 provider 契约与中性公共逻辑（Phase 1.6 WP7.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP7.1

职责:
- 定义 ``RuntimeContext`` 与 ``RuntimeProvider`` 最小契约；
- 承载启动/预检/健康监控/收尾等运行时钩子的中性分派；
- 后端专有实现放在 ``sqlite.py`` / ``pg.py``，由 profile providers ``runtime``
  槽位按需懒加载。

边界:
- 本模块不得 import 任何 PG 专有模块或读取后端 env 字面量；
- SQLite 文件/WAL/``sqlite3.connect`` 细节只在 ``sqlite`` provider。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from meta.core.backend_contracts import (
    get_profile,
    list_profiles,
    resolve_provider,
    resolve_runtime_backend,
)

__all__ = [
    'RuntimeContext',
    'RuntimeProvider',
    'provider_for_connection',
    'resolve_runtime_provider',
]


@dataclass
class RuntimeContext:
    """启动/健康监控钩子的中性上下文。"""

    backend: str
    db_path: Optional[str] = None
    data_source: Any = None
    test_namespace: bool = False
    strict: bool = True
    thresholds: Any = None


class RuntimeProvider:
    """运行时 provider 最小契约（默认行为等价中性 no-op / SQLite 兼容口径）。"""

    backend: Optional[str] = None
    label: str = ''
    is_file_based: bool = False
    # 是否允许运行时隐式初始化（auth/menu/种子/ML 等直连脚本）
    supports_runtime_init: bool = True
    # 服务初始化是否传入文件路径（非文件型后端传 None）
    passes_db_path_to_services: bool = True

    # -- 路径 / 数据源 ----------------------------------------------------
    def default_db_path(self) -> Optional[str]:
        return None

    def resolve_db_path(self, db_path: Optional[str] = None) -> Optional[str]:
        if db_path is not None:
            return db_path
        return self.default_db_path()

    def data_source_argument(self, ctx: RuntimeContext) -> Optional[str]:
        return ctx.db_path if self.is_file_based else None

    def create_data_source(self, ctx: RuntimeContext) -> Any:
        from meta.core.datasource import create_runtime_data_source

        return create_runtime_data_source(self.data_source_argument(ctx))

    def service_db_path(self, ctx: RuntimeContext) -> Optional[str]:
        return ctx.db_path if self.passes_db_path_to_services else None

    def monitor_db_path(self, ctx: RuntimeContext) -> Optional[str]:
        return ctx.db_path if self.is_file_based else None

    # -- 启动钩子 ---------------------------------------------------------
    def prepare_database(self, ctx: RuntimeContext) -> None:
        """数据源创建前的预检（文件/WAL 等）；默认 no-op。"""
        return None

    def startup_preflight(self, ctx: RuntimeContext) -> None:
        """ApplicationBuilder 启动预检钩子；默认 no-op。"""
        return None

    def server_startup_checks(self, ctx: RuntimeContext) -> None:
        """create_app 启动后检查钩子；默认复用 startup_preflight。"""
        self.startup_preflight(ctx)

    def configure_audit_store(self, ctx: RuntimeContext,
                              include_indexes: bool = False) -> None:
        """审计存储的后端直连增强（建索引/补表等）；默认 no-op。"""
        return None

    def post_startup(self, ctx: RuntimeContext) -> None:
        """运行时种子/菜单初始化；默认 no-op。"""
        return None

    # -- 健康监控 ---------------------------------------------------------
    def create_health_monitor(self, ctx: RuntimeContext) -> Any:
        raise NotImplementedError

    def handles_connection_string(self, value: Any) -> bool:
        return False

    # -- 收尾 -------------------------------------------------------------
    def finalize_data_source(self, data_source: Any) -> None:
        """编排关闭失败时的单数据源兜底收尾；默认 no-op。"""
        return None

    def shutdown(self, ctx: RuntimeContext) -> None:
        return None

    # -- 元信息 -----------------------------------------------------------
    def mechanism(self) -> str:
        profile = get_profile(self.backend)
        return profile.capabilities.isolation_mechanism


def _backend_for_data_source(data_source: Any) -> Optional[str]:
    dialect = str(getattr(data_source, 'dialect', '') or '').lower()
    if not dialect:
        return None
    for profile in list_profiles():
        if dialect in tuple(d.lower() for d in profile.dialects):
            return profile.name
    return None


def resolve_runtime_provider(
    backend: Optional[str] = None,
    data_source: Any = None,
) -> RuntimeProvider:
    """按显式 backend/数据源方言/运行时 env 解析 runtime provider。"""
    if backend is None and data_source is not None:
        backend = _backend_for_data_source(data_source)
    if backend is None:
        backend = resolve_runtime_backend()
    return resolve_provider(backend, 'runtime')


def provider_for_connection(value: Any) -> Optional[RuntimeProvider]:
    """按连接串前缀匹配 provider；未匹配返回 None。"""
    if value is None:
        return None
    for profile in list_profiles():
        try:
            provider = resolve_provider(profile.name, 'runtime')
        except Exception:  # noqa: BLE001 - experimental 缺 provider 时跳过
            continue
        if provider.handles_connection_string(value):
            return provider
    return None
