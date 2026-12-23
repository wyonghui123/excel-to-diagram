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

from datetime import date
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope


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
    on_day = _day(on_date) or date.today().isoformat()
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
