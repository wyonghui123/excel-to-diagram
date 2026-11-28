# -*- coding: utf-8 -*-
"""值归一工具 —— 时间串 / 空值判定 / 数值转换的单一实现。

口径（Spec FR-002）:
- 只沉淀与业务语义无关的纯函数；字段级规则、容差口径不在此处。
- `is_blank` 唯一语义：None 或全空白字符串算空；0 / '0' / False 均不算空。
- 时间串统一为秒级 `YYYY-MM-DD HH:MM:SS` / `YYYY-MM-DD`，不做时区与业务日历处理。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

#: 秒级时间串格式（数据库文本列统一口径）
TIME_FORMAT = '%Y-%m-%d %H:%M:%S'

#: 日期串格式
DATE_FORMAT = '%Y-%m-%d'


def now_str() -> str:
    """当前本地时间（秒级，`YYYY-MM-DD HH:MM:SS`）。"""
    return datetime.now().strftime(TIME_FORMAT)


def today_str() -> str:
    """当前本地日期（`YYYY-MM-DD`）。"""
    return date.today().strftime(DATE_FORMAT)


def is_blank(value: Any) -> bool:
    """None 或全空白字符串视为空；数值 0 / '0' / False 均非空。"""
    return value is None or (isinstance(value, str) and not value.strip())


def as_float(value: Any) -> Optional[float]:
    """尽力转 float；空值或不可转换时返回 None（不抛异常）。"""
    if is_blank(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    'TIME_FORMAT', 'DATE_FORMAT',
    'now_str', 'today_str', 'is_blank', 'as_float',
]
