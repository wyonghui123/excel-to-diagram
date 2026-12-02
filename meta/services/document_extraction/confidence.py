# -*- coding: utf-8 -*-
"""头字段置信度与告警合并（M4 T4-1）。

- 置信度口径见 spec §5.5 / constants.CONFIDENCE_WEIGHTS：头字段加权均值，
  缺失字段按 0 计；只在 finalize 计算一次并写入 ``confidence_avg``。
- 本模块只做纯计算，不读写数据库。
"""

from typing import Any, Dict, Iterable, List, Optional

from meta.services.document_extraction import constants as C


def compute_confidence(field_rows: Optional[Iterable[Dict[str, Any]]]) -> float:
    """按 ``CONFIDENCE_WEIGHTS`` 计算头字段置信度加权均值（缺失按 0 计）。"""
    scores: Dict[str, float] = {}
    for row in field_rows or []:
        if int(row.get('line_no') or 0) != 0:
            continue
        key = row.get('field_key')
        if key not in C.CONFIDENCE_WEIGHTS or key in scores:
            continue
        try:
            scores[key] = float(row.get('confidence') or 0)
        except (TypeError, ValueError):
            scores[key] = 0.0
    total = sum(
        C.CONFIDENCE_WEIGHTS[key] * value for key, value in scores.items())
    return round(total, 4)


def merge_warnings(*groups: Optional[Iterable[str]]) -> List[str]:
    """合并多个告警集合并按首次出现顺序去重。"""
    merged: List[str] = []
    for group in groups:
        for item in group or []:
            if item and item not in merged:
                merged.append(item)
    return merged