# -*- coding: utf-8 -*-
"""[P8-B5b-2] 维度引擎端口的 services 侧实现登记。

由组合根 `meta/api/wiring.py` 的 register_pdp_ports() 导入本模块完成登记；
core 侧只经 `meta.core.pdp.ports.get_dimension_engine` 延迟解析。

工厂内部延迟解析 DimensionScopeEngine 类，保留既有用例对
`meta.services.dimension_scope_engine.DimensionScopeEngine` 的 monkeypatch。
"""
from meta.core.hook_registry import register_hook
from meta.core.pdp.ports import (
    DATA_PERMISSION_FILTER_HOOK,
    DATA_PERMISSION_SERVICE_HOOK,
    HAS_PERMISSION_HOOK,
    PERMISSION_RESOLVER_HOOK,
    register_dimension_engine,
)


def build_dimension_engine(data_source):
    """按 data_source 构造 DimensionScopeEngine（延迟解析，保持 patch 语义）。"""
    from meta.services.dimension_scope_engine import DimensionScopeEngine
    return DimensionScopeEngine(data_source)


def build_permission_resolver(data_source):
    """按 data_source 构造 PermissionResolver（延迟解析，保持 patch 语义）。"""
    from meta.services.permission_resolver import PermissionResolver
    return PermissionResolver(data_source)


def build_data_permission_service(data_source):
    """按 data_source 构造 DataPermissionService（延迟解析，保持 patch 语义）。"""
    from meta.services.data_permission_service import DataPermissionService
    return DataPermissionService(data_source)


def build_data_permission_filter(data_source):
    """按 data_source 构造 DataPermissionFilter（延迟解析，保持 patch 语义）。"""
    from meta.services.data_permission_filter import DataPermissionFilter
    return DataPermissionFilter(data_source)


def check_has_permission(user_id, permission):
    """校验用户权限码（延迟解析，保持 patch 语义）。"""
    from meta.services.permission_service import has_permission as _has_permission
    return _has_permission(user_id, permission)


register_dimension_engine(build_dimension_engine)
register_hook(PERMISSION_RESOLVER_HOOK, build_permission_resolver, replace=True)
register_hook(DATA_PERMISSION_SERVICE_HOOK, build_data_permission_service,
              replace=True)
register_hook(DATA_PERMISSION_FILTER_HOOK, build_data_permission_filter,
              replace=True)
register_hook(HAS_PERMISSION_HOOK, check_has_permission, replace=True)