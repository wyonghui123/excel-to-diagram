# -*- coding: utf-8 -*-
"""迁移适配器注册表（spec FR-001 / NFR-008）。

内核只通过本注册表按 `kind` 取适配器，因此新增轨道（如 `external`）
只需 `register(adapter)`，内核零改动。
"""

import logging

from .errors import MODE_NOT_ALLOWED, MigrationError

logger = logging.getLogger(__name__)

_REQUIRED_METHODS = ('plan', 'simulate', 'apply', 'verify', 'rollback')


class AdapterRegistry:
    """kind → 适配器实例。运行期只读，注册只在启动阶段。"""

    def __init__(self):
        self._adapters = {}

    def register(self, adapter) -> None:
        kind = getattr(adapter, 'kind', None)
        if not kind:
            raise ValueError('adapter 缺少 kind 属性')
        missing = [name for name in _REQUIRED_METHODS
                   if not callable(getattr(adapter, name, None))]
        if missing:
            raise ValueError('adapter %s 缺少方法: %s'
                             % (kind, ', '.join(missing)))
        self._adapters[kind] = adapter

    def get(self, kind: str):
        adapter = self._adapters.get(kind)
        if adapter is None:
            raise MigrationError(
                MODE_NOT_ALLOWED,
                'kind=%s 未注册适配器（可用: %s）'
                % (kind, ', '.join(sorted(self._adapters)) or '无'))
        return adapter

    def kinds(self):
        return sorted(self._adapters)


def build_default_registry(data_source) -> AdapterRegistry:
    """构建默认注册表；适配器惰性导入，避免包级循环依赖。"""
    from .config_adapter import ConfigAdapter
    from .data_adapter import DataAdapter
    from .schema_adapter import SchemaAdapter

    registry = AdapterRegistry()
    registry.register(SchemaAdapter(data_source))
    registry.register(DataAdapter(data_source))
    registry.register(ConfigAdapter(data_source))
    return registry
