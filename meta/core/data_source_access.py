# -*- coding: utf-8 -*-
"""[P8-B5] 默认元数据库数据源访问（下沉自 meta.services.query_service）。

core 内的 BOEngine / 协作身份 / 数据质量 / 水位线等组件需要默认元数据库
数据源，但 core 不得反向 import 领域服务。本模块持有同一份模块级缓存，
由 core 与 services 共用；`query_service._get_data_source` 保留为同名再导出，
既有调用点语义不变。
"""
from typing import Any, Optional

_data_source_instance: Optional[Any] = None


def get_data_source() -> Optional[Any]:
    """默认元数据库数据源；初始化失败返回 None（与历史行为一致）。"""
    global _data_source_instance
    if _data_source_instance is None:
        try:
            from meta.core.bo_framework import bo_framework
            ds = getattr(bo_framework, '_data_source', None)
            if ds is not None:
                _data_source_instance = ds
            else:
                from meta.core.datasource import get_data_source as _factory
                from meta.core.db_path import get_meta_db_path
                _data_source_instance = _factory(
                    'sqlite', database=get_meta_db_path())
        except Exception:
            pass
    return _data_source_instance


__all__ = ['get_data_source', '_data_source_instance']