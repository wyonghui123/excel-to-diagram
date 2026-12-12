# -*- coding: utf-8 -*-
"""[P8-B5b] 权限维度静态映射表（下沉自 meta.services.permission_dimension_engine）。

`RESOURCE_TABLE_MAP` / `PARENT_FIELD_MAP` 是 hierarchies.yaml 的纯数据派生结果，
core 的写范围校验按「对象类型 → 表名 / 父字段」拼 SQL 时需要它们，故真源落在 core；
services 侧同包再导出，既有 import 点（api / tests）不变。

数据源：`meta.core.hierarchy_loader`（hierarchies.yaml，经 loader 读，不硬编码）。
"""
from meta.core.hierarchy_loader import (
    get_extra_entity_table_map,
    get_parent_info_map,
    get_table_map,
)

# [Rule Convergence M1 2026-11-07] 层级映射统一读 hierarchies.yaml（经 loader）。
# 保留 relationship / annotation 两项：它们是实体映射，但不是层级链成员。
RESOURCE_TABLE_MAP = dict(get_table_map())
RESOURCE_TABLE_MAP.update(get_extra_entity_table_map('relationship', 'annotation'))

PARENT_FIELD_MAP = {
    obj: info[2] for obj, info in get_parent_info_map().items()
}

__all__ = ['RESOURCE_TABLE_MAP', 'PARENT_FIELD_MAP']