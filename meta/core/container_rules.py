# -*- coding: utf-8 -*-
"""容器 / 包装规则 —— 混装维度词表与判定原语的唯一真源（SOT-25 / MD-34）。

消费方（全部只引用本模块，禁止各写一份字面量）：
  - 守卫 ``pack_spec_mixing_dimensions_valid``（W2）
  - 装箱判定原语 ``container_compatibility``（W5）
  - ``work_execution_service`` 的分箱分组（W6）

词表准入：字段必须真实存在于**确认行或 HU** 上；新增维度必须与数据来源
同一次改动登记。``MIXING_DIMENSIONS`` 只收 ``item_id`` / ``batch_id`` /
``org_id``（``pack_spec.mixing_constraint`` 的合法取值）。库位级守卫另有
``LOCATION_MIXING_DIMENSIONS``（``stock_status`` 取自 ``inventory_balances``，
确认行上没有，故不并入 pack_spec 词表）。
"""
from __future__ import annotations

from typing import Any, Iterable, List, Mapping, Optional

#: ``pack_spec.mixing_constraint`` 允许出现的维度名。
MIXING_DIMENSIONS = frozenset({'item_id', 'batch_id', 'org_id'})

#: 派生维度：值不在确认行 / HU 上，读时从关联主数据解析（SOT-36）。
#: 现仅危险品隔离组 ``segregation_group``（来源 ``dangerous_goods``）。
DG_SEGREGATION_DIMENSION = 'segregation_group'
DERIVED_MIXING_DIMENSIONS = frozenset({DG_SEGREGATION_DIMENSION})

#: 库位级混装的**额外**维度：值只存在于库存余额（``inventory_balances``），
#: 确认行 / HU 上没有，因此不进入 ``MIXING_DIMENSIONS`` 的 pack_spec 词表。
LOCATION_MIXING_DIMENSIONS = frozenset({'stock_status'})

#: 判定原语接受的完整维度词表 = 直取维度 ∪ 派生维度 ∪ 库位级维度。
_ALLOWED_DIMENSIONS = (MIXING_DIMENSIONS | DERIVED_MIXING_DIMENSIONS
                       | LOCATION_MIXING_DIMENSIONS)

#: 维度比较模式。
#:   equal    —— 值必须相同（默认：同一容器内同维度值一致才可合并）
#:   distinct —— 值必须不同（互斥，如不相容货类）
_COMPARE_MODES = ('equal', 'distinct')


def _is_missing(value: Any) -> bool:
    """维度值缺失：None / 空串（含全空白）视为不可比较。"""
    return value is None or (isinstance(value, str) and not value.strip())


def container_compatibility(
        existing: Optional[Mapping], candidate: Optional[Mapping],
        dimensions: Iterable[str], *,
        incompatibility: Optional[Mapping[str, str]] = None) -> List[str]:
    """比较两条容器内容在指定维度上是否可合并，返回冲突维度名。

    Args:
        existing: 容器内已有内容（维度 → 值）。
        candidate: 待放入内容（维度 → 值）。
        dimensions: 参与比较的维度名，必须是 ``_ALLOWED_DIMENSIONS`` 的子集
            （``pack_spec`` 只能用 ``MIXING_DIMENSIONS``）。
        incompatibility: 可选模式覆盖 ``{维度: 'equal'|'distinct'}``；
            默认 ``equal``（值不同即冲突）。``distinct`` 用于互斥场景。

    Returns:
        冲突维度名列表（按 ``dimensions`` 顺序、去重）。

    Raises:
        ValueError: 维度名不在词表内 / 模式非法 —— 配置错误必须暴露，
            不得静默忽略。

    缺失语义：任一维度的值为 None 或空串时视为**不可比较**，与任何值
    （包括另一个 None）都冲突，禁止“空对空合并”。
    """
    names: List[str] = []
    for name in dimensions or ():
        if name not in names:
            names.append(name)
    rules = dict(incompatibility or {})

    unknown = [name for name in names if name not in _ALLOWED_DIMENSIONS]
    unknown += [name for name in rules if name not in _ALLOWED_DIMENSIONS]
    if unknown:
        raise ValueError(
            '未知混装维度：{0}；可选：{1}'.format(
                '、'.join(sorted(set(unknown))),
                '、'.join(sorted(_ALLOWED_DIMENSIONS))))

    invalid = {name: mode for name, mode in rules.items()
               if mode not in _COMPARE_MODES}
    if invalid:
        raise ValueError(
            '非法的混装比较模式：{0}；可选：{1}'.format(
                invalid, '、'.join(_COMPARE_MODES)))

    left = existing or {}
    right = candidate or {}
    conflicts: List[str] = []
    for name in names:
        old_value, new_value = left.get(name), right.get(name)
        if _is_missing(old_value) or _is_missing(new_value):
            conflicts.append(name)
            continue
        same = old_value == new_value
        mode = rules.get(name, 'equal')
        if mode == 'equal' and not same:
            conflicts.append(name)
        elif mode == 'distinct' and same:
            conflicts.append(name)
    return conflicts


__all__ = [
    'MIXING_DIMENSIONS',
    'LOCATION_MIXING_DIMENSIONS',
    'DERIVED_MIXING_DIMENSIONS',
    'DG_SEGREGATION_DIMENSION',
    'container_compatibility',
]
