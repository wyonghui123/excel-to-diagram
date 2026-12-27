# -*- coding: utf-8 -*-
"""定价契约（X3 ↔ D04 的唯一通道）。

X3 定价计算需要物料结构配置内核（BOM/配置项展开校验），该实现属制造域
D04。X3 若直接 import 会出现 X3→业务域反向静态依赖（T19）。
本契约用运行时解析（importlib）提供实现，调用方只依赖 L0 契约。

注意：只暴露「实例工厂 + 错误类型判定」，不复制任何配置展开逻辑。
"""
from importlib import import_module

ITEM_STRUCTURE_CONFIG = 'meta.services.item_structure_config_service'


def item_structure_config_service(data_source):
    """物料结构配置内核（D04 实现，定价配置项展开校验用）。"""
    module = import_module(ITEM_STRUCTURE_CONFIG)
    return module.ItemStructureConfigService(data_source)


def item_structure_config_error():
    """返回 ItemStructureConfigError 类型（供 raise/except 使用）。"""
    module = import_module(ITEM_STRUCTURE_CONFIG)
    return module.ItemStructureConfigError
