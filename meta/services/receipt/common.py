# -*- coding: utf-8 -*-
"""[MODULE] 收货单服务共享错误类型与模块级 helper

[DESCRIPTION] 从 receipt_service.py 抽出的 ReceiptError、表名/数值 helper。
叶子逻辑模块：只依赖 constants 与标准库。
"""
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from meta.core.bo_error import BoDomainError
from meta.core.coercion import now_str as _now  # noqa: F401  (供同包子模块再导出)
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import round_amount
from meta.core.metadata_resolver import MetadataResolver


def _header_table() -> str:
    return MetadataResolver.table_name('receipt', 'receipts')

def _line_table() -> str:
    return MetadataResolver.table_name('receipt_line', 'receipt_lines')

# [阶段二 M2 2026-11-19] 统一交付物理模型：读走 receipts / receipt_lines
# 兼容视图（旧列名不变），写只落 deliveries / delivery_lines（禁双写）。
def _write_header_table() -> str:
    return MetadataResolver.table_name('delivery', 'deliveries')

def _write_line_table() -> str:
    return MetadataResolver.table_name('delivery_line', 'delivery_lines')

def _schedule_table() -> str:
    return MetadataResolver.table_name('purchase_order_schedule', 'purchase_order_schedules')

def _order_table() -> str:
    return MetadataResolver.table_name('purchase_order', 'purchase_orders')

def _order_line_table() -> str:
    return MetadataResolver.table_name('purchase_order_line', 'purchase_order_lines')

def _allocation_table() -> str:
    return MetadataResolver.table_name('demand_allocation', 'demand_allocations')

def _type_table() -> str:
    return MetadataResolver.table_name('type_definition', 'type_definitions')

def _location_table() -> str:
    return MetadataResolver.table_name('location', 'locations')

def _party_relation_table() -> str:
    return MetadataResolver.table_name('party_relation', 'party_relations')

def _param_table() -> str:
    return MetadataResolver.table_name('control_parameter_def', 'control_parameter_defs')

def _param_value_table() -> str:
    return MetadataResolver.table_name('control_parameter_value', 'control_parameter_values')

def _org_table() -> str:
    return MetadataResolver.table_name('org', 'orgs')

def _org_function_table() -> str:
    return MetadataResolver.table_name('org_function', 'org_functions')

class ReceiptError(BoDomainError, ValueError):
    """收货守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 *, code: Optional[str] = None, details: Any = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)

def _blank(value: Any) -> bool:
    return value is None or value == ''

def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')

def _dec(value: Any, field_name: str = 'qty') -> Decimal:
    """数量统一走 Decimal，避免浮点比较把 0.1+0.2 判成超收。"""
    return as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=ReceiptError,
        message='数量必须是数字', field_name=field_name, rule='RC_QTY_INVALID')

def _q4(value: Decimal) -> Decimal:
    return round_amount(value, 4)
