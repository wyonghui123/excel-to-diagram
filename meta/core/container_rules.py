# -*- coding: utf-8 -*-
"""容器 / 包装规则常量 —— 混装维度词表的唯一真源（SOT-25 / MD-34）。

消费方（全部只引用本常量，禁止各写一份字面量）：
  - 守卫 ``pack_spec_mixing_dimensions_valid``（W2）
  - 装箱判定原语 ``container_compatibility``（W5，后续在本模块追加）
  - ``work_execution_service`` 的分箱分组（W6）

词表准入：字段必须真实存在于**确认行或 HU** 上；新增维度必须与数据来源
同一次改动登记。当前只收 ``item_id`` / ``batch_id`` / ``org_id``。
"""
from __future__ import annotations

#: ``pack_spec.mixing_constraint`` 允许出现的维度名。
MIXING_DIMENSIONS = frozenset({'item_id', 'batch_id', 'org_id'})

__all__ = ['MIXING_DIMENSIONS']
