# -*- coding: utf-8 -*-
"""CAP-23 结算 / 耗用单摘要装配。

寄售结算、寄售耗用、客户寄售耗用三处 `_summary` 逐字同构（仅单号字段与
数值字段不同）。本模块只做 DTO 装配，不读库、不做状态判断：

  · id / 单号 / status / 数值字段 / idempotent 固定顺序
  · lines 非 None 时追加 line_count 与 lines
"""

from typing import Any, Callable, Dict, Iterable, List, Optional


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build_summary(header: Dict[str, Any], *, idempotent: bool,
                  doc_no_field: str,
                  number_fields: Iterable[str] = (),
                  number: Optional[Callable[[Any], Any]] = None,
                  lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """装配单据摘要。

    header: 源行；doc_no_field: 单号列名（settlement_no / consumption_no）；
    number_fields: 需转数值的字段（按传入顺序插入 idempotent 之前）；
    number: 数值转换器，缺省保留 None 的 float 转换；
    lines: 非 None 时追加 line_count / lines。
    """
    convert = number or _to_float
    data: Dict[str, Any] = {
        'id': _to_int(header.get('id')),
        doc_no_field: header.get(doc_no_field),
        'status': header.get('status'),
    }
    for field in number_fields:
        data[field] = convert(header.get(field))
    data['idempotent'] = idempotent
    if lines is not None:
        data['line_count'] = len(lines)
        data['lines'] = lines
    return data