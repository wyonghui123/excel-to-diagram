# -*- coding: utf-8 -*-
"""[P8-B5b-2] 维度引擎端口：core 只依赖端口，不反向 import 领域服务。

背景:
  core 的写范围校验 / 数据权限拦截 / 派生流程 / 新旧系统对比都需要
  `DimensionScopeEngine`，但实现真源在 meta.services（域层）。core → services
  的反向 import 违反分层契约（L0/L1 不得依赖 L3–L4）。

做法:
  与 meta.core.hook_registry 同一口径：组合根 `meta/api/wiring.py` 在启动装配时
  导入 `meta.services.pdp_ports_impl` 完成登记；core 侧只调 get_dimension_engine()。
  未登记时 fail-fast 抛 HookNotRegistered（中文说明），**不静默回退**到
  `from meta.services...`，否则分层棘轮形同虚设。

测试:
  登记的工厂内部延迟解析类（`from meta.services.dimension_scope_engine import ...`），
  因此既有用例对 `meta.services.dimension_scope_engine.DimensionScopeEngine`
  的 monkeypatch 仍然生效。
"""
from typing import Any, Callable, Optional, Protocol, runtime_checkable

from meta.core.hook_registry import get_hook, register_hook, registered_hooks

#: 端口名（`<domain>.<capability>`，与 hook_registry 约定一致）。
DIMENSION_ENGINE_HOOK = 'pdp.dimension_engine'
PERMISSION_RESOLVER_HOOK = 'pdp.permission_resolver'
DATA_PERMISSION_SERVICE_HOOK = 'pdp.data_permission_service'
DATA_PERMISSION_FILTER_HOOK = 'pdp.data_permission_filter'
HAS_PERMISSION_HOOK = 'pdp.has_permission'


@runtime_checkable
class DimensionEnginePort(Protocol):
    """core 侧实际用到的维度引擎能力（构造入参固定为 data_source）。"""

    def expand_dimension_values(self, permission_set_id: int) -> dict:
        """展开角色维度值：{维度码: include/exclude/wildcard 结构}。"""

    def derive_data_conditions(self, permission_set_id: int) -> dict:
        """派生数据条件：{BO: SQL WHERE 片段}。"""


@runtime_checkable
class PermissionResolverPort(Protocol):
    """PDP 决策入口（core 只声明 check 一个方法）。"""

    def check(self, user, action: str, resource_type: str,
              resource=None, resource_id=None) -> bool:
        """True=Allow / False=Deny。"""


@runtime_checkable
class DataPermissionServicePort(Protocol):
    """显式数据权限读写（core 只声明以下两个方法）。"""

    def get_allowed_resource_ids(self, user_id, resource_type) -> Optional[set]:
        """取用户对某 BO 授权可见的资源 ID 集合。"""

    def add_data_permission(self, user_id, resource_type, resource_id,
                            permission_level, inherit_to_children=True) -> Any:
        """新增一条数据权限（创建后自动授权用）。"""


@runtime_checkable
class DataPermissionFilterPort(Protocol):
    """数据权限过滤服务（core 用到 perm_service 与 apply_filter）。"""

    perm_service: Any

    def apply_filter(self, object_type: str, user_id, conditions) -> list:
        """把数据权限条件叠加到查询条件上。"""


def register_dimension_engine(
    factory: Callable[[Any], DimensionEnginePort],
    *, replace: bool = True,
) -> None:
    """登记维度引擎工厂（由组合根调用；重复登记默认覆盖）。"""
    register_hook(DIMENSION_ENGINE_HOOK, factory, replace=replace)


def is_dimension_engine_registered() -> bool:
    """端口是否已登记（供「缺失即跳过」语义的调用方判定）。"""
    return DIMENSION_ENGINE_HOOK in registered_hooks()


def get_dimension_engine(data_source: Any) -> DimensionEnginePort:
    """按 data_source 取维度引擎；未登记时抛 HookNotRegistered（中文错误）。"""
    return get_hook(DIMENSION_ENGINE_HOOK)(data_source)


def get_permission_resolver(data_source: Any) -> PermissionResolverPort:
    """按 data_source 取 PDP 决策器；未登记时抛 HookNotRegistered。"""
    return get_hook(PERMISSION_RESOLVER_HOOK)(data_source)


def get_data_permission_service(data_source: Any) -> DataPermissionServicePort:
    """按 data_source 取显式数据权限服务；未登记时抛 HookNotRegistered。"""
    return get_hook(DATA_PERMISSION_SERVICE_HOOK)(data_source)


def get_data_permission_filter(data_source: Any) -> DataPermissionFilterPort:
    """按 data_source 取数据权限过滤器；未登记时抛 HookNotRegistered。"""
    return get_hook(DATA_PERMISSION_FILTER_HOOK)(data_source)


def has_permission(user_id, permission: str) -> bool:
    """校验用户是否具备某权限码；未登记时抛 HookNotRegistered。"""
    return get_hook(HAS_PERMISSION_HOOK)(user_id, permission)


__all__ = [
    'DIMENSION_ENGINE_HOOK', 'PERMISSION_RESOLVER_HOOK',
    'DATA_PERMISSION_SERVICE_HOOK', 'DATA_PERMISSION_FILTER_HOOK',
    'HAS_PERMISSION_HOOK',
    'DimensionEnginePort', 'PermissionResolverPort',
    'DataPermissionServicePort', 'DataPermissionFilterPort',
    'register_dimension_engine', 'is_dimension_engine_registered',
    'get_dimension_engine', 'get_permission_resolver',
    'get_data_permission_service', 'get_data_permission_filter',
    'has_permission',
]