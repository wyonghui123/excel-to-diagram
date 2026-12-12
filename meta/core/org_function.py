# -*- coding: utf-8 -*-
"""[P5 2026-12-12] 组织职能码唯一代码真源。

背景：`org_functions.function_type` 的合法值域在元模型里**未声明**
（`meta/schemas/org.yaml:546` 只以 `target_type: org_function` 引用该 BO，
无独立对象声明，T0 实测 `MetadataResolver.get_table_name('org_function')`
返回 None），历史上散落 5 份字面量副本。本模块收敛为单点：

- `OrgFunctionService.add_function` 的合法集合直接引用 `ALL`（同一对象）；
- 收货 / 调拨 / 寻源 / party 镜像 / 守卫的职能字面量统一改引用具体常量。

P6 候选：在 YAML 中补 `org_function` 对象的 `enum_values` 后，本模块改为
从元模型派生（届时只需替换 `ALL` 的构造方式，消费方不变）。
"""

ADMINISTRATIVE = 'administrative'
LEGAL_ENTITY = 'legal_entity'
MANAGEMENT_UNIT = 'management_unit'
PROCUREMENT = 'procurement'
ACCOUNTING = 'accounting'
PROFIT_CENTER = 'profit_center'
COST_CENTER = 'cost_center'
SALES = 'sales'
WAREHOUSE = 'warehouse'
MANUFACTURING = 'manufacturing'
INVENTORY = 'inventory'
STORAGE = 'storage'

#: 合法职能码全集（与 `OrgFunctionService.add_function` 校验集合逐位一致，共 12 个）
ALL = frozenset({
    ADMINISTRATIVE, LEGAL_ENTITY, MANAGEMENT_UNIT, PROCUREMENT, ACCOUNTING,
    PROFIT_CENTER, COST_CENTER, SALES, WAREHOUSE, MANUFACTURING, INVENTORY,
    STORAGE,
})