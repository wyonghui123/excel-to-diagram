# -*- coding: utf-8 -*-
"""日期窗口统一工具（TM 主数据 / 运价有效期唯一实现）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md §2.6 / SSOT S4。

语义约定（ISO YYYY-MM-DD 字符串比较）：
  · 主数据生效窗口（carrier_capability / carrier_qualification / transport_lane）
    使用闭区间 end_inclusive=True；
  · 运价有效期（rate_record）沿用定价引擎半开区间 [valid_from, valid_to)，
    使用 end_inclusive=False；
  · None / 空串表示开放边界（-∞ / +∞）。
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Optional

_DATE_PREFIX_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})')


def normalize_date(value: Any) -> Optional[str]:
    """统一为 YYYY-MM-DD；空 / None 返回 None；日期时间取日期部分。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    text = str(value).strip()
    if not text:
        return None
    match = _DATE_PREFIX_RE.match(text)
    if match:
        return match.group(1)
    return text


def is_within(day: Any, valid_from: Any, valid_to: Any, *,
              end_inclusive: bool = True) -> bool:
    """判断 day 是否落在 [valid_from, valid_to]（闭）或 [from, to)（半开）内。"""
    target = normalize_date(day)
    if target is None:
        return False
    start = normalize_date(valid_from)
    end = normalize_date(valid_to)
    if start is not None and target < start:
        return False
    if end is not None:
        if end_inclusive:
            if target > end:
                return False
        else:
            if target >= end:
                return False
    return True


def windows_overlap(a_from: Any, a_to: Any, b_from: Any, b_to: Any, *,
                    end_inclusive: bool = True) -> bool:
    """判断两个日期窗口是否重叠；None 视为开放边界（-∞ / +∞）。"""
    a_start = normalize_date(a_from)
    a_end = normalize_date(a_to)
    b_start = normalize_date(b_from)
    b_end = normalize_date(b_to)

    if a_start is not None and b_end is not None:
        if end_inclusive:
            if a_start > b_end:
                return False
        else:
            if a_start >= b_end:
                return False
    if b_start is not None and a_end is not None:
        if end_inclusive:
            if b_start > a_end:
                return False
        else:
            if b_start >= a_end:
                return False
    return True
