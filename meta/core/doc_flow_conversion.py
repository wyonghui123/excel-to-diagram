# -*- coding: utf-8 -*-
"""转单共用助手：取号 + 写边入口 + 余量扣减（CD-1 / CAP-10 一期）。

为 ``/derive`` 与 ``create_from_*`` 提供同一份转单语义，不引入第二套规则或
余量引擎：

- 取号：委托 ``DocumentNumberService.allocate_for``（numbering owner）；已有
  编号不重复取号；取号必须在事务外调用（序列引擎硬约束）。
- 写边：委托 ``meta.core.doc_flow_attach.attach_edge``（7 元组幂等 + Σ 校验）。
- 余量扣减：``pool_consumed`` / ``open_quantity`` / ``resolve_quantity`` 为
  唯一实现，``doc_flow_derive_engine`` 与 ``doc_flow_service`` 共用。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Optional

QTY_EPSILON = 1e-9
DEFAULT_POOL = 'default'

_POOL_CONSUMED_SQL = """SELECT
     COALESCE(SUM(CASE WHEN status='active' AND quantity_sign='normal'
                       THEN quantity ELSE 0 END), 0)
   - COALESCE(SUM(CASE WHEN status='active' AND quantity_sign='red'
                       THEN quantity ELSE 0 END), 0)
   FROM doc_flow_edges
   WHERE source_bo=? AND source_id=? AND source_item=? AND pool=?"""


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True)
class OpenQuantity:
    """源行在指定数量池的未结量快照（active 正向 − active 红字）。"""

    source_qty: float
    consumed_qty: float
    open_qty: float


class ConversionQtyError(Exception):
    """转单数量校验错误（code/message/status 与服务层错误码一致）。"""

    def __init__(self, code: str, message: str, status: int = 400,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = dict(details or {})


def pool_consumed(app_ds, source_bo: str, source_id: Any,
                  source_item: str = '',
                  pool: str = DEFAULT_POOL) -> float:
    """指定池内该源行的已消耗量（active 正向 − active 红字）。"""
    rows = app_ds.execute(
        _POOL_CONSUMED_SQL,
        (source_bo, str(source_id), source_item, pool),
    ).fetchall()
    return _num(rows[0][0]) if rows else 0.0


def open_quantity(app_ds, *, source_bo: str, source_id: Any,
                  source_item: str = '', source_qty: Any,
                  pool: str = DEFAULT_POOL) -> OpenQuantity:
    """计算源行未结量；所有转单/派生入口共用同一 Σ 口径。"""
    total = _num(source_qty)
    consumed = pool_consumed(app_ds, source_bo, source_id, source_item, pool)
    return OpenQuantity(
        source_qty=total,
        consumed_qty=consumed,
        open_qty=total - consumed,
    )


def resolve_quantity(state: OpenQuantity, requested: Any = None, *,
                     source_id: Any = None,
                     source_item: str = '') -> float:
    """校验/推导本次转单数量；缺省取未结量，超量或已结清抛统一错误。"""
    if requested is None:
        if state.open_qty <= QTY_EPSILON:
            raise ConversionQtyError(
                'DOC_FLOW_QTY_INVALID',
                '上游已结清，无可用数量: {0}'.format(source_id), 400)
        return state.open_qty
    qty = _num(requested)
    if not math.isfinite(qty) or qty <= 0:
        raise ConversionQtyError(
            'DOC_FLOW_QTY_INVALID',
            'quantity 必须是大于 0 的有限数', 400)
    if qty > state.open_qty + QTY_EPSILON:
        raise ConversionQtyError(
            'DOC_FLOW_QTY_EXCEEDED', '本次生成数量超过未结量', 409, {
                'source_id': source_id,
                'source_item': source_item,
                'open_qty': state.open_qty,
                'requested': qty,
            })
    return qty


def allocate_conversion_number(ds, object_type: str, *,
                               document_type_id: Any = None,
                               business_date: Any = None,
                               date_field: Optional[str] = None,
                               payload: Optional[Dict[str, Any]] = None,
                               required: bool = False,
                               existing: Any = None) -> Optional[str]:
    """统一转单取号入口：已有编号不重复取号；其余委托 numbering owner。

    Args:
        ds: 数据源（取号必须在调用方事务之外执行）
        object_type: 目标 BO id
        document_type_id: 单据类型 id（写入 payload.document_type_id）
        business_date: 业务日期（写入 payload[date_field]）
        date_field: 业务日期字段名（如 order_date / transfer_date）
        payload: 额外取号字段（不覆盖显式 document_type_id / 业务日期）
        required: 缺失类型/日期或被调方取号失败时是否抛错（由调用方语义决定）
        existing: 已有编号；非空时直接返回，避免重复取号
    """
    if existing not in (None, ''):
        return str(existing)
    data = dict(payload or {})
    if document_type_id not in (None, '') and 'document_type_id' not in data:
        data['document_type_id'] = document_type_id
    if date_field and business_date not in (None, ''):
        data.setdefault(date_field, business_date)
    if not data.get('document_type_id') and document_type_id in (None, ''):
        if required:
            from meta.services.document_number_service import (
                DocumentNumberError)
            raise DocumentNumberError(
                '缺少单据类型，无法取号', rule='NUMBER_TYPE_REQUIRED')
        return None
    if date_field and business_date in (None, '') and not data.get(date_field):
        if required:
            from meta.services.document_number_service import (
                DocumentNumberError)
            raise DocumentNumberError(
                '缺少取号日期', rule='NUMBER_DATE_REQUIRED')
        return None
    from meta.services.document_number_service import DocumentNumberService
    return DocumentNumberService(ds).allocate_for(
        object_type, data, required=required)


def write_conversion_edge(app_ds, platform_ds, rule_id: str, source_id: Any,
                          target_id: Any, quantity: Any, **kwargs) -> bool:
    """转单写边统一入口（委托 doc_flow_attach，7 元组幂等 + Σ 校验）。"""
    from meta.core.doc_flow_attach import attach_edge
    return attach_edge(app_ds, platform_ds, rule_id, source_id, target_id,
                       quantity, **kwargs)
