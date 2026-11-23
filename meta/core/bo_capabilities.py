# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] BO 类型模型 / 能力矩阵加载器（spec-bo-generalization-p4 §3）。

唯一来源：``meta/config/bo_capabilities.yaml``。检查器（G6）与脚手架（G5）
统一从这里取「类型 → 能力 / 约束」，禁止在 Python 里写死类型白名单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

import yaml

#: 配置路径（与 effects.yaml 同目录）
CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'bo_capabilities.yaml'

#: 已实现判定的约束键；新增约束必须同时补检查逻辑，否则加载期报错
KNOWN_CONSTRAINTS = frozenset({
    'rules_require_document',
    'forbid_transitions',
    'forbid_action_runtime',
    'allowed_status_values',
    'allowed_flows',
    'required_effects',
})

#: 能力矩阵中允许出现的列（仅描述能力，不参与判定）
KNOWN_CAPABILITIES = frozenset({
    'state_machine', 'lines', 'posting', 'generic_crud', 'events',
})


class CapabilityConfigError(ValueError):
    """能力矩阵配置非法（缺键 / 重复类型 / 未知约束键）。"""


@dataclass(frozen=True)
class BoTypeDef:
    """一种 BO 类型及其能力 / 约束声明。"""

    id: str
    label: str
    categories: frozenset
    capabilities: Dict[str, str] = field(default_factory=dict)
    constraints: Dict[str, object] = field(default_factory=dict)

    def flag(self, name: str) -> bool:
        return bool(self.constraints.get(name))


def _alias_category(category: str) -> str:
    """按 models_enums 的别名表归一（读取层同口径）。"""
    from meta.core.models_enums import SEMANTICS_CATEGORY_ALIASES

    normalized = SEMANTICS_CATEGORY_ALIASES.get(category)
    return normalized.value if normalized is not None else category


def _parse(path: Path) -> Dict[str, BoTypeDef]:
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except OSError as exc:
        raise CapabilityConfigError('能力矩阵不可读 {0}: {1}'.format(path, exc))
    if not isinstance(data, dict):
        raise CapabilityConfigError('能力矩阵必须是映射: {0}'.format(path))

    types: Dict[str, BoTypeDef] = {}
    seen_category: Dict[str, str] = {}
    for index, item in enumerate(data.get('types') or []):
        where = 'bo_capabilities.yaml[{0}]'.format(index)
        if not isinstance(item, dict):
            raise CapabilityConfigError('{0}: 项必须是映射'.format(where))
        type_id = str(item.get('id') or '').strip()
        if not type_id:
            raise CapabilityConfigError('{0}: 缺少 id'.format(where))
        if type_id in types:
            raise CapabilityConfigError('{0}: 类型 {1} 重复'.format(where, type_id))

        raw_categories = item.get('categories') or []
        if not isinstance(raw_categories, list) or not raw_categories:
            raise CapabilityConfigError('{0}: categories 不能为空'.format(where))
        categories = frozenset(str(value) for value in raw_categories)
        for category in categories:
            owner = seen_category.get(category)
            if owner and owner != type_id:
                raise CapabilityConfigError(
                    '{0}: category {1} 同时属于 {2} 与 {3}'.format(
                        where, category, owner, type_id))
            seen_category[category] = type_id

        capabilities = item.get('capabilities') or {}
        if not isinstance(capabilities, dict):
            raise CapabilityConfigError('{0}: capabilities 必须是映射'.format(where))
        unknown = set(capabilities) - KNOWN_CAPABILITIES
        if unknown:
            raise CapabilityConfigError('{0}: 未知能力列 {1}'.format(
                where, ', '.join(sorted(unknown))))

        constraints = item.get('constraints') or {}
        if not isinstance(constraints, dict):
            raise CapabilityConfigError('{0}: constraints 必须是映射'.format(where))
        unknown = set(constraints) - KNOWN_CONSTRAINTS
        if unknown:
            raise CapabilityConfigError(
                '{0}: 未知约束 {1}（需同时实现检查逻辑）'.format(
                    where, ', '.join(sorted(unknown))))

        types[type_id] = BoTypeDef(
            id=type_id,
            label=str(item.get('label') or type_id),
            categories=categories,
            capabilities={str(k): str(v) for k, v in capabilities.items()},
            constraints=dict(constraints),
        )
    if not types:
        raise CapabilityConfigError('能力矩阵未声明任何类型: {0}'.format(path))
    return types


@lru_cache(maxsize=4)
def _cached(path_str: str) -> Dict[str, BoTypeDef]:
    return _parse(Path(path_str))


def load_types(path: Optional[Path] = None) -> Dict[str, BoTypeDef]:
    """加载全部类型定义（返回副本，避免调用方修改缓存）。"""
    target = Path(path) if path else CONFIG_PATH
    return dict(_cached(str(target)))


def type_for_category(category: Optional[str],
                      path: Optional[Path] = None) -> Optional[BoTypeDef]:
    """按对象 `semantics.category` 解析类型；未分类返回 None。

    原值优先（如 YAML 显式写 transactional 就按 transaction 归类），
    其次按别名归一后匹配，与运行期 yaml_loader 同一口径。
    """
    if not category:
        return None
    types = load_types(path)
    for type_def in types.values():
        if category in type_def.categories:
            return type_def
    normalized = _alias_category(category)
    if normalized != category:
        for type_def in types.values():
            if normalized in type_def.categories:
                return type_def
    return None


def validate_config(path: Optional[Path] = None) -> List[str]:
    """配置自检：解析成功即返回问题列表（空 = 通过）。"""
    try:
        load_types(path)
    except CapabilityConfigError as exc:
        return [str(exc)]
    return []


__all__ = [
    'BoTypeDef', 'CONFIG_PATH', 'CapabilityConfigError', 'KNOWN_CAPABILITIES',
    'KNOWN_CONSTRAINTS', 'load_types', 'type_for_category', 'validate_config',
]
