# -*- coding: utf-8 -*-
"""uid 覆盖范围判定（S1）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §3.1 FR-1（v1.2 收紧：不是所有租户表都需要跨实例身份）

规则：只有「单据头 + 主数据」需要 uid。

- 需要：``business_document``（含别名 ``transactional``）、``master_data``、
  ``core_entity``（本项目中 party / items / uom / 组织等主数据均标此类）、``business_object``
- 不需要：``business_document_line``（用「父 uid + 行号」定位）、``business_config``
  （含别名 ``configuration``）、``relationship`` / ``relation``、``system_entity``、
  ``security_entity``、``auxiliary``、``meta_object``、``test``、``*_anchor``
- 视图与写锚没有自有物理表，一律不生成

注意：本模块只回答「要不要 uid」；「能不能被跨实例引用」由 schema 的
``exchangeable`` 决定，两者不是一回事。
"""

from __future__ import annotations

from meta.core.models_enums import SEMANTICS_CATEGORY_ALIASES

#: 需要跨实例身份的对象语义类别（白名单）
UID_CATEGORIES = frozenset({
    'business_document',
    'transactional',
    'master_data',
    'core_entity',
    'business_object',
})

#: 明确排除的配置表（schema 里标为 core_entity，但语义属配置，不需要跨实例身份）
UID_DENYLIST = frozenset({
    'number_sequences',
    'tenant_settings',
    'system_settings',
    # [EM-P0-2 2026-12-18] orgs 为既有安全组织表（能力类型由 support 修正为
    # master_data 时需保持 0 新列）；跨实例身份以 code 约定为准。
    'orgs',
})

#: 读取层别名归一：直接复用 models_enums.SEMANTICS_CATEGORY_ALIASES（单一真源，含 link_entity）
_CATEGORY_ALIASES = {
    str(alias): target.value
    for alias, target in SEMANTICS_CATEGORY_ALIASES.items()
}


def normalize_category(raw) -> str:
    """归一半语义类别取值（``transactional`` → ``business_document``）。"""
    value = str(raw or '').strip().lower()
    return _CATEGORY_ALIASES.get(value, value)


def category_of(meta_object) -> str:
    """取对象的归一化 ``semantics.category``（缺失返回空串）。"""
    return normalize_category(
        getattr(getattr(meta_object, 'semantics', None), 'category', '')
    )


def needs_uid(meta_object) -> bool:
    """该对象是否需要跨实例唯一 uid（单据头 / 主数据）。"""
    if getattr(meta_object, 'is_view', False):
        return False
    if (getattr(meta_object, 'table_name', '') or '') in UID_DENYLIST:
        return False
    # 延迟导入：schema_generator 顶部会导入本模块，避免循环依赖
    from meta.core.schema_generator import resolve_tenancy

    if resolve_tenancy(meta_object) != 'tenant':
        return False
    return category_of(meta_object) in UID_CATEGORIES
