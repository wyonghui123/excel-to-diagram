# -*- coding: utf-8 -*-
"""[B1-2 2026-12-23] 税率解析唯一实现（tax_rates 单一事实裁定）。

语义真源 = ``meta/schemas/tax_rate.yaml`` 顶层声明
``temporal_semantics: half_open``：区间 ``[effective_from, effective_to)``，
``effective_to IS NULL`` 表示长期有效。解析前断言声明一致，不符立即抛
``ValueError``（不静默按错误语义取数）。

规则：
  · 条件：``effective_from <= on_date AND (effective_to IS NULL OR on_date < effective_to)``
  · 排序：``ORDER BY effective_from DESC, id DESC LIMIT 1``
  · 租户：``apply_tenant_scope(..., table='tax_rates', data_source=...)``
  · 无命中返回 ``None``；数据库 / 租户异常原样上抛。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Optional

from meta.core.amount_kernel import AmountError
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import canonical_mode
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)


class TaxRateMissingError(AmountError):
    """指定税码在业务日期无生效税率（镜像 CurrencyRateMissing）。"""

    def __init__(self, message: str = '', *, tax_code_id: Any = None,
                 on_date: Any = None, tenant_id: Optional[int] = None,
                 field_name: Optional[str] = None,
                 rule: str = 'tax_rate_missing',
                 code: str = 'TAX_RATE_MISSING', details: Any = None):
        super().__init__(
            message or '缺少生效税率: tax_code=%s @ %s' % (
                tax_code_id, on_date),
            rule=rule, details=details, code=code, field_name=field_name)
        self.tax_code_id = tax_code_id
        self.on_date = on_date
        self.tenant_id = tenant_id


def _assert_temporal_semantics() -> None:
    from meta.core.masterdata_registry import temporal_semantics_of
    actual = temporal_semantics_of('tax_rate')
    if actual != 'half_open':
        raise ValueError(
            'tax_rate.temporal_semantics 必须为 half_open，当前=%r'
            '（不再静默按错误语义取数）' % (actual,))


def _day(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    text = str(value).strip()
    return text[:10] if text else None


def is_effective(row: Dict[str, Any], on_date: Any) -> bool:
    """纯函数：半开区间判定（``effective_from <= d < effective_to``）。"""
    on_day = _day(on_date)
    if on_day is None or not isinstance(row, dict):
        return False
    start = _day(row.get('effective_from'))
    if start is None or start > on_day:
        return False
    end = _day(row.get('effective_to'))
    if end is not None and on_day >= end:
        return False
    return True


def ranges_overlap(a_from: Any, a_to: Any, b_from: Any, b_to: Any) -> bool:
    """纯函数：两个半开区间 ``[from, to)`` 是否重叠（None 结束 = +∞）。"""
    start_a, end_a = _day(a_from), _day(a_to)
    start_b, end_b = _day(b_from), _day(b_to)
    if start_a is None or start_b is None:
        return False
    if end_a is not None and start_b >= end_a:
        return False
    if end_b is not None and start_a >= end_b:
        return False
    return True


def resolve_tax_rate(data_source, tax_code_id: Any, on_date: Any = None, *,
                     tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """返回 ``{'id', 'rate_percent', 'effective_from', 'effective_to'}``；无命中 None。"""
    _assert_temporal_semantics()
    if tax_code_id in (None, ''):
        return None
    on_day = _day(on_date)
    if on_day is None:
        logger.warning(
            '[tax_rate_resolver] 缺少业务日期，回落今日（兼容路径）: '
            'tax_code_id=%s', tax_code_id)
        on_day = date.today().isoformat()
    sql, params = apply_tenant_scope(
        'SELECT id, rate_percent, effective_from, effective_to FROM tax_rates'
        ' WHERE tax_code_id = ?'
        ' AND effective_from <= ?'
        ' AND (effective_to IS NULL OR ? < effective_to)'
        ' ORDER BY effective_from DESC, id DESC LIMIT 1',
        [tax_code_id, on_day, on_day],
        'tax_rates', tenant_id=tenant_id, data_source=data_source)
    rows = data_source.query(sql, params)
    if not rows:
        return None
    row = rows[0]
    return {
        'id': row.get('id'),
        'rate_percent': row.get('rate_percent'),
        'effective_from': _day(row.get('effective_from')),
        'effective_to': _day(row.get('effective_to')),
    }


def resolve_required_tax_rate(data_source, tax_code_id: Any,
                              on_date: Any, *,
                              tenant_id: Optional[int] = None
                              ) -> Dict[str, Any]:
    """新路径必填业务日期：无生效税率抛 :class:`TaxRateMissingError`。"""
    on_day = _day(on_date)
    if on_day is None:
        logger.warning(
            '[tax_rate_resolver] 缺少业务日期，回落今日（兼容路径）: '
            'tax_code_id=%s', tax_code_id)
        on_day = date.today().isoformat()
    row = resolve_tax_rate(data_source, tax_code_id, on_day,
                           tenant_id=tenant_id)
    if row is None:
        raise TaxRateMissingError(
            tax_code_id=tax_code_id, on_date=on_day, tenant_id=tenant_id,
            details={'tax_code_id': tax_code_id, 'on_date': on_day})
    return row


def _tax_code_rounding(data_source, tax_code_id: Any, *,
                       tenant_id: Optional[int] = None) -> str:
    """读取税码舍入模式；缺表 / 缺列 / 查询异常回落 ``round``。"""
    try:
        sql, params = apply_tenant_scope(
            'SELECT rounding FROM tax_codes WHERE id = ?',
            [tax_code_id], 'tax_codes',
            tenant_id=tenant_id, data_source=data_source)
        rows = data_source.query(sql, params)
    except Exception as exc:  # noqa: BLE001 - 旧库缺表容错
        logger.warning('[tax_rate_resolver] 读取税码舍入方式失败，回落 round: %s',
                       exc)
        return 'round'
    if not rows:
        return 'round'
    raw = rows[0].get('rounding')
    return canonical_mode(raw, strict=False, default=None) or 'round'


def resolve_tax_context(data_source, tax_code_id: Any, on_date: Any = None, *,
                        tenant_id: Optional[int] = None
                        ) -> Optional[Dict[str, Any]]:
    """返回税码在某业务日期的完整税率上下文（单税码）。

    ``date_fallback`` 标记调用方未给业务日期、解析回落今日；无生效税率返回
    ``None``。``rounding`` 来自 ``tax_codes.rounding``（缺表回落 ``round``）。
    """
    on_day = _day(on_date)
    date_fallback = on_day is None
    if date_fallback:
        on_day = date.today().isoformat()
    row = resolve_tax_rate(data_source, tax_code_id, on_day,
                           tenant_id=tenant_id)
    if row is None:
        return None
    rate_percent = as_decimal_or_raise(
        row.get('rate_percent'), default=REQUIRE_VALUE,
        error_cls=AmountError, rule='AMOUNT_TAX_RATE_INVALID',
        message='税率非法: %r' % (row.get('rate_percent'),),
        details={'tax_code_id': tax_code_id, 'tax_rate_id': row.get('id')})
    return {
        'tax_code_id': tax_code_id,
        'tax_rate_id': row.get('id'),
        'rate_percent': rate_percent,
        'effective_from': row.get('effective_from'),
        'effective_to': row.get('effective_to'),
        'rounding': _tax_code_rounding(
            data_source, tax_code_id, tenant_id=tenant_id),
        'tax_rounding_level': 'line',
        'on_date': on_day,
        'date_fallback': date_fallback,
    }


def find_rate_id(data_source, tax_code_id: Any, effective_from: Any, *,
                 tenant_id: Optional[int] = None) -> Optional[Any]:
    """按 ``(tax_code_id, effective_from)`` 精确匹配查行 id（种子幂等判定用）。

    与 :func:`resolve_tax_rate` 分工：本函数不做有效期解析，仅判断某一起始日
    是否已存在行；租户过滤与异常语义与解析器保持一致（异常原样上抛）。
    """
    if tax_code_id in (None, ''):
        return None
    start_day = _day(effective_from)
    if start_day is None:
        return None
    sql, params = apply_tenant_scope(
        'SELECT id FROM tax_rates WHERE tax_code_id = ? AND effective_from = ?'
        ' ORDER BY id DESC LIMIT 1',
        [tax_code_id, start_day],
        'tax_rates', tenant_id=tenant_id, data_source=data_source)
    rows = data_source.query(sql, params)
    return rows[0].get('id') if rows else None
