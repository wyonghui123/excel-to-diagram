# -*- coding: utf-8 -*-
"""[DP-04 2026-11-22] 声明式计算字段（明细聚合到表头）。

YAML::

    computed:
      - field: total_amount
        from: lines          # 目前只支持 lines（明细 → 表头）
        aggregate: sum       # sum / count / min / max / avg
        source_field: amount
        scale: 4             # 可选，四舍五入位数

边界：含税、折扣、汇率等公式仍属领域算法，不放进 YAML。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping

logger = logging.getLogger(__name__)

AGGREGATES = ('sum', 'count', 'min', 'max', 'avg')


def _number(value: Any) -> float:
    """与领域侧 `_num` 一致：None/空串按 0，无法解析按 0。"""
    if value in (None, ''):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _declared(meta_obj: Any) -> List[Dict[str, Any]]:
    return [item for item in (getattr(meta_obj, 'computed', None) or ())
            if isinstance(item, Mapping) and item.get('field') and item.get('aggregate')]


def apply_computed(meta_obj: Any, lines: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """按声明把明细聚合为表头字段；未声明返回空字典。"""
    result: Dict[str, Any] = {}
    rows = list(lines or ())
    for decl in _declared(meta_obj):
        aggregate = str(decl['aggregate']).lower()
        if aggregate not in AGGREGATES:
            logger.warning('[computed] 不支持的聚合: %s', aggregate)
            continue
        source = decl.get('source_field')
        if aggregate == 'count':
            value = len(rows)
        else:
            numbers = [_number(row.get(source)) for row in rows]
            if not numbers:
                value = 0.0 if aggregate == 'sum' else None
            elif aggregate == 'sum':
                value = sum(numbers)
            elif aggregate == 'min':
                value = min(numbers)
            elif aggregate == 'max':
                value = max(numbers)
            else:
                value = sum(numbers) / len(numbers)
        scale = decl.get('scale')
        if scale is not None and isinstance(value, (int, float)):
            value = round(value, int(scale))
        result[str(decl['field'])] = value
    return result
