# -*- coding: utf-8 -*-
"""[P8-B5] 维度授权链常量与数据形态 helper（下沉自 meta.services.dimension_scope_engine）。

core 内的写范围 / 数据权限拦截器需要把 HIERARCHY_CHAIN、EXTENDED_CHAIN_*、
`_dim_*` 等当数据与纯函数使用，但 core 不得反向 import 领域服务；故常量与
helper 的真源落在 core，services 侧改从此处导入（同包再导出，调用点不变）。

数据源：
  - 层级链 / 父子映射：`meta.core.hierarchy_loader`（hierarchies.yaml）
  - 只读维度标记：`meta.core.dimension_object_mapping_loader`
"""
from typing import Dict, Set

from meta.core.dimension_object_mapping_loader import (
    get_dimension_object_mapping_loader,
)
from meta.core.hierarchy_loader import (
    get_extra_entity_table_map,
    get_parent_info_map,
    get_scope_chain,
    get_table_map,
)


def _dim_include_values(dim_data) -> set:
    """获取维度的 include 集合

    [P5 修复 2026-07-26] 兼容两种返回结构:
      - 旧结构 (Set[int]): expand_dimension_values 返回 Dict[str, Set[int]]
        此时 dim_data 是 set, 整个 set 即为 include
      - 新结构 (Dict[str, Set]): Spec 08 要求 Dict[str, Dict[str, Set]]
        此时 dim_data 是 dict, 读取 'include' 键
    """
    if not dim_data:
        return set()
    if isinstance(dim_data, set):
        return dim_data  # 旧结构: set 即 include
    return dim_data.get('include', set()) or set()


def _dim_is_wildcard(dim_data) -> bool:
    """检查维度是否为通配符 (全维度可见)

    [P5 修复 2026-07-26] 兼容旧结构 (set 无 wildcard 信息, 返回 False)
    """
    if not dim_data:
        return False
    if isinstance(dim_data, set):
        return False  # 旧结构无 wildcard 信息
    return bool(dim_data.get('wildcard', False))


def _dim_exclude_values(dim_data) -> set:
    """获取维度的 exclude 集合

    [P5 修复 2026-07-26] 兼容旧结构 (set 无 exclude 信息, 返回空 set)
    """
    if not dim_data:
        return set()
    if isinstance(dim_data, set):
        return set()  # 旧结构无 exclude 信息
    return dim_data.get('exclude', set()) or set()


def _dim_has_any_values(dim_data) -> bool:
    """检查维度数据是否有任何配置 (include/exclude/wildcard 任一非空)

    [P5 修复 2026-07-26] 兼容两种返回结构:
      - 旧结构 (Set[int]): 非空 set 即视为有值
      - 新结构 (Dict[str, Set]): 检查 include/exclude/wildcard 任一非空

    修复前: 当 expand_dimension_values 返回 set 时, dim_data.get('include')
            抛 AttributeError 'set' object has no attribute 'get',
            异常被 _check_dim_scope 静默捕获 → role 被跳过 → 写权限被拒
    修复后: set 类型直接检查非空, dict 类型走原有逻辑
    """
    if not dim_data:
        return False
    if isinstance(dim_data, set):
        return bool(dim_data)  # 旧结构: 非空 set = 有值
    return bool(
        dim_data.get('include')
        or dim_data.get('exclude')
        or dim_data.get('wildcard')
    )


# [Rule Convergence M1 2026-11-07] 授权链统一读 hierarchies.yaml
# TBD-4 保持现状: product → version → domain → sub_domain (4 层)
HIERARCHY_CHAIN = get_scope_chain()

# [ADDED] 2026-06-03: 系统级业务对象，这些菜单不受维度约束，始终可见
# 自动推导时应排除这些菜单
SYSTEM_LEVEL_BOS = [
    'enum_type',      # 业务配置
    'enum_value',     # 枚举值
    'user',           # 用户与权限管理
    'role',           # 角色
    'user_group',     # 用户组
    'user_group_member',  # 用户组成员
    'audit_log',      # 日志管理
    'scheduled_task', # 任务调度
    'task_queue',     # 任务队列
    'task_execution', # 任务执行
    'ai_async_task',  # AI异步任务
]

# [Rule Convergence M1 2026-11-07] 非授权链 BO 的表名与父级映射由 loader 推导。
_LEVEL_TABLE_MAP = get_table_map()
_LEVEL_PARENT_INFO = get_parent_info_map()
_EXTENDED_OBJECTS = [
    obj for obj in _LEVEL_PARENT_INFO if obj not in HIERARCHY_CHAIN
]

VERSION_AWARE_BOS = {
    obj: _LEVEL_TABLE_MAP[obj]
    for obj in _EXTENDED_OBJECTS
    if obj in _LEVEL_TABLE_MAP
}
VERSION_AWARE_BOS.update(get_extra_entity_table_map('relationship'))

EXTENDED_CHAIN_PARENT = {
    obj: _LEVEL_PARENT_INFO[obj][2] for obj in _EXTENDED_OBJECTS
}
# 锚点 HIERARCHY BO/上层对象：第一跳到达的父对象
EXTENDED_CHAIN_ANCHOR = {
    obj: _LEVEL_PARENT_INFO[obj][0] for obj in _EXTENDED_OBJECTS
}

# [V1.1.8 2026-06-15] 关系类 BO 的"叶子字段 + 目标 BO"映射
#   relationship 的 source_bo_id / target_bo_id 指向 business_objects.id
#   当 yaml 给 relationship 配 filter_type=chain, field=source_bo_id 时,
#   _build_chain_condition 需要知道"沿 source_bo_id → business_objects → service_modules → ..."
#   这个映射表显式告诉"chain 起点字段 + 跳到的下一级 BO"
LEAF_CHAIN_FIELD = {
    'relationship': {
        'source_bo_id': 'business_object',   # 跳到 business_object
        'target_bo_id': 'business_object',   # 跳到 business_object
    },
}
ALWAYS_VISIBLE_BOS = {
    'enum_type', 'enum_value', 'user', 'role', 'user_group',
    'user_group_member', 'audit_log', 'permission', 'menu',
    'scheduled_task', 'task_queue', 'task_execution', 'ai_async_task',
}


def drop_read_only_dimensions(
    expanded: Dict[str, Set[int]]
) -> Dict[str, Set[int]]:
    """[Q12 M3-1b] 剔除只读维度（写路径专用）

    YAML 标记 read_only=true 的维度（如 position）只参与读范围过滤，
    写路径不得据其放行：剔除后 expanded 不含该维度键，写校验分支自然跳过。

    返回新 dict，不修改入参；非只读维度原样保留。
    """
    if not expanded:
        return expanded
    loader = get_dimension_object_mapping_loader()
    return {
        code: values
        for code, values in expanded.items()
        if not loader.is_read_only(code)
    }


__all__ = [
    'HIERARCHY_CHAIN', 'SYSTEM_LEVEL_BOS', 'VERSION_AWARE_BOS',
    'EXTENDED_CHAIN_PARENT', 'EXTENDED_CHAIN_ANCHOR',
    'LEAF_CHAIN_FIELD', 'ALWAYS_VISIBLE_BOS', 'drop_read_only_dimensions',
]