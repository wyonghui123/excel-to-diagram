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
from typing import Any, Callable, Protocol, runtime_checkable

from meta.core.hook_registry import get_hook, register_hook, registered_hooks

#: 端口名（`<domain>.<capability>`，与 hook_registry 约定一致）。
DIMENSION_ENGINE_HOOK = 'pdp.dimension_engine'


@runtime_checkable
class DimensionEnginePort(Protocol):
    """core 侧实际用到的维度引擎能力（构造入参固定为 data_source）。"""

    def expand_dimension_values(self, permission_set_id: int) -> dict:
        """展开角色维度值：{维度码: include/exclude/wildcard 结构}。"""

    def derive_data_conditions(self, permission_set_id: int) -> dict:
        """派生数据条件：{BO: SQL WHERE 片段}。"""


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


__all__ = [
    'DIMENSION_ENGINE_HOOK',
    'DimensionEnginePort',
    'register_dimension_engine',
    'is_dimension_engine_registered',
    'get_dimension_engine',
]