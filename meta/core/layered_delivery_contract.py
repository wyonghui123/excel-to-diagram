# -*- coding: utf-8 -*-
"""L0-L5 分层交付 Phase 0 守卫契约（spec-layered-config-delivery §7 / §9 / §12 / §13）。

本项目前只持有审计与验收入口所需的**单一**层编码、Config Package 禁入表/目标
与已知元数据债务登记；运行期 component registry / 包应用策略仍由 CD-4 的
代码 owner 模块声明，本模块不复制第二份 component 清单。
"""
from __future__ import annotations

from typing import Dict, Tuple

#: 交付分层唯一代码真源（L0 平台核心 → L5 交易/运行数据）
DELIVERY_LAYERS: Tuple[str, ...] = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5')

DELIVERY_LAYER_LABELS = {
    'L0': '平台/通用产品核心',
    'L1': '扩展包（Extension Package）',
    'L2': '客户化配置（Customizing / Config Package）',
    'L3': '开发扩展模块（DEM）',
    'L4': '主数据种子 / 主数据',
    'L5': '交易 / 运行数据',
}

#: Config Package 禁止承载的表：L5 运行数据、属性/特征值表、属性提升记录
CONFIG_PACKAGE_FORBIDDEN_TABLES: Tuple[str, ...] = (
    'doc_flow_edges',
    'party_attribute_values',
    'item_attribute_values',
    'batch_attribute_values',
    'attribute_promotion',
)

#: Rule Package / rule_model 目标禁止承载的对象（类型字典、转单规则、属性值/提升）
RULE_PACKAGE_FORBIDDEN_TARGETS: Tuple[str, ...] = (
    'type_definition',
    'type_definitions',
    'doc_flow_rule',
    'doc_flow_rules',
    'doc_flow_edges',
    'party_attribute_values',
    'item_attribute_values',
    'batch_attribute_values',
    'attribute_promotion',
)

#: 未来通用 Customizing Package 模块命名（用于禁入字面量扫描）
CONFIG_PACKAGE_MODULE_PATTERN = '*customizing_package*.py'

#: 层编码声明唯一 owner（禁止生产代码另建第二份层清单）
LAYER_LIST_OWNER = 'meta/core/layered_delivery_contract.py'

#: CD-4/AI-L6/AI-L7 契约前置：component registry/升级预览/扩展包词表代码 owner（审计跳过/比对）
COMPONENT_REGISTRY_OWNER = 'meta/core/customizing_package.py'
UPGRADE_PREVIEW_OWNER = 'meta/core/upgrade_preview_contract.py'
EXTENSION_PACKAGE_OWNER = 'meta/core/extension_package_contract.py'

#: 已知元数据债务（CD-x 落地前只在审计中以 info 登记，不阻断 --strict）
#: CD-3 已把 doc_flow_rule 迁入 meta/schemas/doc_flow_rule.yaml（含 tenant_id），
#: 当前无遗留债务（保留空映射以便后续新债务显式登记审计）。
KNOWN_METADATA_DEBT: Dict[str, str] = {}
