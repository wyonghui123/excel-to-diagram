# -*- coding: utf-8 -*-
"""值归一工具 —— 时间串 / 空值判定 / 数值转换的单一实现。

口径（Spec FR-002）:
- 只沉淀与业务语义无关的纯函数；字段级规则、容差口径不在此处。
- `is_blank` 唯一语义：None 或全空白字符串算空；0 / '0' / False 均不算空。
- 时间串统一为秒级 `YYYY-MM-DD HH:MM:SS` / `YYYY-MM-DD`，不做时区与业务日历处理。
"""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

#: 秒级时间串格式（数据库文本列统一口径）
TIME_FORMAT = '%Y-%m-%d %H:%M:%S'

#: 日期串格式
DATE_FORMAT = '%Y-%m-%d'


def now_str() -> str:
    """当前本地时间（秒级，`YYYY-MM-DD HH:MM:SS`）。"""
    return datetime.now().strftime(TIME_FORMAT)


def now_iso() -> str:
    """当前本地时间（秒级 ISO，`YYYY-MM-DDTHH:MM:SS`，用 T 分隔）。"""
    return datetime.now().isoformat(timespec='seconds')


def today_str() -> str:
    """当前本地日期（`YYYY-MM-DD`）。"""
    return date.today().strftime(DATE_FORMAT)


def is_blank(value: Any) -> bool:
    """None 或全空白字符串视为空；数值 0 / '0' / False 均非空。"""
    return value is None or (isinstance(value, str) and not value.strip())


def as_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    """尽力转 float；空值或不可转换时返回 ``default``（默认 None，不抛异常）。"""
    if is_blank(value):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    """尽力转 int；空值或不可转换时返回 ``default``（默认 None，不抛异常）。"""
    if is_blank(value):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_decimal(value: Any, default: Optional[Decimal] = None) -> Optional[Decimal]:
    """尽力转 Decimal；空值或不可转换时返回 ``default``（不抛异常）。

    需要「非法即报错」的守卫场景用 ``guard_support.as_decimal``，两者语义不同。
    """
    if is_blank(value):
        return default
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default


def as_text(value: Any, *, strip: bool = False, default: str = '') -> str:
    """字符串归一：None 返回 ``default``；``strip=True`` 时去首尾空白。"""
    if value is None:
        return default
    text = str(value)
    return text.strip() if strip else text


#: 字符串布尔真值白名单（大小写与首尾空白不敏感）
TRUE_TOKENS = ('1', 'true', 'yes', 'y')


def as_bool(value: Any) -> bool:
    """布尔归一：字符串按白名单 ``1/true/yes/y`` 判真，其余字符串判假。

    非字符串走 ``bool(value)``；``None`` 判假，``0`` / ``False`` 判假。
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in TRUE_TOKENS
    return bool(value)


def as_date(value: Any, default: Optional[date] = None) -> Optional[date]:
    """宽松解析日期；空值或不可解析时返回 ``default``（默认 None）。

    口径: ``datetime`` / ``date`` 直接取日期部分；字符串只接受严格的 10 位
    ``YYYY-MM-DD``（容忍带时间的写法时取前 10 位），不做宽松的 8 位基本格式解析。
    """
    if is_blank(value):
        return default
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    if len(text) != 10:  # 只认 10 位 YYYY-MM-DD，拒绝 8 位基本格式等宽松写法
        return default
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return default


def as_datetime(value: Any,
                default: Optional[datetime] = None) -> Optional[datetime]:
    """宽松解析时间；空值或不可解析时返回 ``default``（默认 None）。

    口径: ``datetime`` 原样返回；其余按 ISO 文本解析，不做时区归一，
    也不做多格式回落——需要「库内 DATETIME 多格式回落」的场景由调用方声明。
    """
    if isinstance(value, datetime):
        return value
    if not value:
        return default
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return default


def as_json(text: Any, default: Any = None) -> Any:
    """把库内 JSON 文本解析为对象；None / 空串 / 非法文本返回 ``default``。

    只做文本 → 对象的单向解析，不处理已是 dict / list 的入参。
    """
    if text is None or text == '':
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def as_json_value(value: Any, default: Any = None) -> Any:
    """读取库内 JSON 列：兼容 SQLite 文本与 PG jsonb 原生 dict/list。"""
    if isinstance(value, (dict, list)):
        return value
    return as_json(value, default)


#: 数值近似比较的默认容差（浮点累加噪音量级，业务容差不走这里）
EPSILON = Decimal('1e-9')


def _as_decimal(value: Any) -> Optional[Decimal]:
    return as_decimal(value)


def nearly_equal(left: Any, right: Any, tolerance: Any = EPSILON) -> bool:
    """数值近似相等；任一侧不可转换或容差非法时返回 False（判定不放宽）。"""
    lhs, rhs = _as_decimal(left), _as_decimal(right)
    edge = _as_decimal(tolerance)
    if lhs is None or rhs is None or edge is None:
        return False
    return abs(lhs - rhs) <= edge


__all__ = [
    'TIME_FORMAT', 'DATE_FORMAT', 'EPSILON', 'TRUE_TOKENS',
    'now_str', 'now_iso', 'today_str', 'as_json_value',
    'is_blank', 'as_float', 'as_int', 'as_decimal', 'as_text', 'as_bool',
    'as_date', 'as_datetime', 'as_json', 'nearly_equal',
]
