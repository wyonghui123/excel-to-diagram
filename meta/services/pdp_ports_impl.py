# -*- coding: utf-8 -*-
"""[P8-B5b-2] 维度引擎端口的 services 侧实现登记。

由组合根 `meta/api/wiring.py` 的 register_pdp_ports() 导入本模块完成登记；
core 侧只经 `meta.core.pdp.ports.get_dimension_engine` 延迟解析。

工厂内部延迟解析 DimensionScopeEngine 类，保留既有用例对
`meta.services.dimension_scope_engine.DimensionScopeEngine` 的 monkeypatch。
"""
from meta.core.pdp.ports import register_dimension_engine


def build_dimension_engine(data_source):
    """按 data_source 构造 DimensionScopeEngine（延迟解析，保持 patch 语义）。"""
    from meta.services.dimension_scope_engine import DimensionScopeEngine
    return DimensionScopeEngine(data_source)


register_dimension_engine(build_dimension_engine)