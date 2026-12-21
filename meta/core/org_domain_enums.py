# -*- coding: utf-8 -*-
"""[OD-P0 2026-12-18] 组织域元数据枚举 seed 唯一代码真源。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.1 / §2.11.2

职责:
  · 仅声明需要播种到平台 `enum_types` / `enum_values` 的组织域枚举值
    （值 + label + 排序 + 启停），由 v623 迁移幂等写入；
  · 运行期/门禁通过 `meta.core.org_domain` 的枚举提供者读取；
  · 不承载行为策略（策略矩阵在 meta/config/org_domain.yaml）。
"""
from __future__ import annotations

from typing import Dict, Tuple

#: (enum_type_id, enum_type_name, ((code, label, name_en), ...))
ENUMS: Tuple[Tuple[str, str, Tuple[Tuple[str, str, str], ...]], ...] = (
    ('org_kind', '组织分类', (
        ('legal_entity', '法人主体', 'legal_entity'),
        ('operating_unit', '运营单位', 'operating_unit'),
        ('team', '团队', 'team'),
        ('hcm_org', '人事组织', 'hcm_org'),
    )),
    ('org_subtype', '组织子类型', (
        ('company', '公司', 'company'),
        ('division', '事业部', 'division'),
        ('department', '部门', 'department'),
        ('business_unit', '业务单元', 'business_unit'),
        ('other', '其他', 'other'),
        ('team', '团队', 'team'),
    )),
    ('org_hierarchy_purpose', '组织层级用途', (
        ('security', '安全/权限层级', 'security'),
        ('management', '人员管理层级', 'management'),
        ('reporting', '汇报层级', 'reporting'),
        ('procurement', '采购层级', 'procurement'),
        ('establishment', '编制层级', 'establishment'),
    )),
    ('position_hierarchy_type', '岗位报告线类型', (
        ('reports_to', '直接汇报', 'reports_to'),
        ('matrix', '矩阵汇报', 'matrix'),
        ('project', '项目汇报', 'project'),
    )),
    ('org_role_type', '组织角色类型', (
        ('manager', '组织负责人', 'manager'),
    )),
    ('org_assignee_type', '组织角色承担者类型', (
        ('employee', '员工', 'employee'),
        ('user', '用户', 'user'),
    )),
    ('org_function_type', '组织职能类型', (
        ('administrative', '行政', 'administrative'),
        ('legal_entity', '法人', 'legal_entity'),
        ('management_unit', '管理单元', 'management_unit'),
        ('procurement', '采购', 'procurement'),
        ('accounting', '会计', 'accounting'),
        ('profit_center', '利润中心', 'profit_center'),
        ('cost_center', '成本中心', 'cost_center'),
        ('sales', '销售', 'sales'),
        ('warehouse', '仓储', 'warehouse'),
        ('manufacturing', '制造', 'manufacturing'),
        ('inventory', '库存', 'inventory'),
        ('storage', '存储', 'storage'),
    )),
    ('org_adjustment_status', '组织调整单状态', (
        ('draft', '草稿', 'draft'),
        ('submitted', '已提交', 'submitted'),
        ('approved', '已审批', 'approved'),
        ('published', '已发布', 'published'),
        ('cancelled', '已取消', 'cancelled'),
    )),
    ('org_hierarchy_def_status', '组织层级定义状态', (
        ('active', '启用', 'active'),
        ('inactive', '停用', 'inactive'),
    )),
    ('org_hierarchy_version_status', '组织层级版本状态', (
        ('draft', '草稿', 'draft'),
        ('published', '已发布', 'published'),
        ('archived', '已归档', 'archived'),
    )),
    ('org_role_assignment_status', '组织角色分派状态', (
        ('active', '启用', 'active'),
        ('inactive', '停用', 'inactive'),
    )),
    ('org_adjustment_item_result', '组织调整明细结果', (
        ('pending', '待处理', 'pending'),
        ('applied', '已应用', 'applied'),
        ('failed', '失败', 'failed'),
        ('skipped', '跳过', 'skipped'),
    )),
    # 合并收口（2026-12-21）：组织域引用实体/调整单范围/调整项类型枚举绑定
    ('org_domain_entity', '组织域引用实体', (
        ('org', '组织', 'org'),
        ('org_unit', '组织单元', 'org_unit'),
    )),
    ('org_adjustment_scope_entities', '组织调整范围实体', (
        ('org', '组织', 'org'),
        ('org_unit', '组织单元', 'org_unit'),
        ('mixed', '混合', 'mixed'),
    )),
    ('org_adjustment_item_type', '组织调整项类型', (
        ('create_org', '创建组织', 'create_org'),
        ('update_org', '更新组织', 'update_org'),
        ('deactivate_org', '停用组织', 'deactivate_org'),
        ('activate_org', '启用组织', 'activate_org'),
        ('move_parent', '调整上级', 'move_parent'),
        ('change_manager', '变更负责人', 'change_manager'),
        ('change_subtype', '变更子类型', 'change_subtype'),
        ('publish_hierarchy', '发布层级', 'publish_hierarchy'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)

#: 枚举值附加元数据（写入 enum_values.metadata，JSON 字符串）
ENUM_VALUE_METADATA: Dict[Tuple[str, str], Dict[str, object]] = {
    ('position_hierarchy_type', 'reports_to'): {'is_primary': True},
}

#: 主类型枚举值（唯一 is_primary）
PRIMARY_VALUES: Dict[str, Tuple[str, ...]] = {
    'position_hierarchy_type': ('reports_to',),
}


def enum_codes() -> Dict[str, Tuple[str, ...]]:
    """返回 {enum_type_id: (code, ...)}（按 sort_order 顺序）。"""
    return {
        enum_type_id: tuple(code for code, _, _ in values)
        for enum_type_id, _, values in ENUMS
    }


def enum_values_map() -> Dict[str, Dict[str, str]]:
    """返回 {enum_type_id: {code: label}}。"""
    return {
        enum_type_id: {code: label for code, label, _ in values}
        for enum_type_id, _, values in ENUMS
    }
