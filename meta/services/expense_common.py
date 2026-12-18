# -*- coding: utf-8 -*-
"""财务费控域公共工具（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §6 / §7

口径:
  · 通用数据访问 / 审计 / outbox / 控制参数 / 金额舍入 / JSON 已上收平台
    `meta.core.domain_repo`，本模块仅做兼容导出，费控专属逻辑留在本模块；
  · 所有服务接收平台 DataSource（SQLiteAdapter 等），同域内共享租户谓词；
  · 本模块不提交事务，事务边界由调用方（服务入口 / action handler / API）控制；
  · 取号统一经 DocumentNumberService 门面（含平台兜底编号）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.coercion import now_iso
from meta.core.domain_error import DomainError
from meta.core.domain_repo import (
    actor_id,
    actor_label,
    audit,
    dumps_json,
    emit_event,
    fetch_all,
    fetch_one,
    get_param,
    has_column,
    insert_row,
    parse_json,
    round_money,
    scoped,
    table_exists,
    today_iso,
    update_row,
)

TABLE_CATEGORY = 'expense_categories'
TABLE_POLICY = 'expense_policies'
TABLE_RULE = 'expense_policy_rules'
TABLE_CLAIM = 'expense_claims'
TABLE_LINE = 'expense_claim_lines'
TABLE_ALLOCATION = 'expense_claim_allocations'
TABLE_FINDING = 'expense_compliance_findings'
TABLE_PAYMENT = 'expense_payments'


class ExpenseError(DomainError):
    """费控域业务错误（统一经 error_mapping 解析 HTTP 状态，缺省 422）。"""

    default_http_status = 422


def fail(code: str, message: str, http_status: Optional[int] = None,
         data: Any = None):
    raise ExpenseError(code, message, http_status, data)


def currency_places(ds, currency_id: Any) -> int:
    if currency_id in (None, '') or not table_exists(ds, 'currencies'):
        return 2
    row = fetch_one(
        ds, 'SELECT decimal_places FROM currencies WHERE id = ?',
        (int(currency_id),))
    if row and row.get('decimal_places') is not None:
        try:
            return int(row['decimal_places'])
        except (TypeError, ValueError):
            return 2
    return 2


def resolve_base_currency_id(ds) -> Optional[int]:
    code = get_param(ds, 'expense_base_currency_code', 'CNY') or 'CNY'
    if not table_exists(ds, 'currencies'):
        return None
    row = fetch_one(
        ds, 'SELECT id FROM currencies WHERE code = ? ORDER BY id LIMIT 1',
        (str(code),))
    return int(row['id']) if row else None


def fx_rate(ds, from_currency_id: Any, to_currency_id: Any,
            date_text: Optional[str] = None) -> Optional[float]:
    """按费用日期取有效汇率：直接汇率优先，缺失读侧取倒数；均无返回 None。"""
    if from_currency_id in (None, '') or to_currency_id in (None, ''):
        return None
    from_id, to_id = int(from_currency_id), int(to_currency_id)
    if from_id == to_id:
        return 1.0
    if not table_exists(ds, 'currency_rates'):
        return None
    as_of = (date_text or today_iso())[:10]

    def _lookup(src: int, dst: int) -> Optional[float]:
        try:
            row = fetch_one(
                ds,
                'SELECT rate FROM currency_rates WHERE currency_id = ? '
                'AND to_currency_id = ? AND valid_from <= ? '
                'ORDER BY valid_from DESC, id DESC LIMIT 1',
                (src, dst, as_of))
        except Exception:  # noqa: BLE001
            return None
        if row and row.get('rate') not in (None, 0):
            return float(row['rate'])
        return None

    direct = _lookup(from_id, to_id)
    if direct:
        return direct
    inverse = _lookup(to_id, from_id)
    if inverse:
        return round(1.0 / inverse, 10)
    return None


def allocate_document_number(ds, object_type: str, payload: Dict[str, Any],
                             fallback: Any = None) -> str:
    """统一经 DocumentNumberService（含平台兜底编号）取号。

    `fallback` 可为字符串或返回字符串的无参函数；未声明 numbering / 取号失败时
    由 `DocumentNumberService.allocate_or_fallback` 统一回落并告警。
    """
    try:
        from meta.core.models import registry
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        if object_type not in registry.get_all():
            register_from_directory(get_yaml_schema_dir())
    except Exception:  # noqa: BLE001
        pass

    if callable(fallback):
        fallback_fn = fallback
    else:
        def fallback_fn():
            return fallback

    number = None
    try:
        from meta.services.document_number_service import DocumentNumberService
        service = DocumentNumberService(ds)
        if hasattr(service, 'allocate_or_fallback'):
            number, _via = service.allocate_or_fallback(
                object_type, payload, fallback_fn)
        else:
            number = service.allocate_for(object_type, payload)
    except Exception:  # noqa: BLE001 - 序列缺失/未绑定 → 回落
        number = None
    if not number:
        number = fallback_fn() if callable(fallback) else fallback
    if not number:
        fail('expense_validation_error', '无法生成单据编号（缺少编号序列）', 422)
    return str(number)


__all__ = [
    'TABLE_ALLOCATION', 'TABLE_CATEGORY', 'TABLE_CLAIM', 'TABLE_FINDING',
    'TABLE_LINE', 'TABLE_PAYMENT', 'TABLE_POLICY', 'TABLE_RULE',
    'ExpenseError', 'actor_id', 'actor_label', 'allocate_document_number',
    'audit', 'currency_places', 'dumps_json', 'emit_event', 'fail',
    'fetch_all', 'fetch_one', 'fx_rate', 'get_param', 'has_column',
    'insert_row', 'now_iso', 'parse_json', 'resolve_base_currency_id',
    'round_money', 'scoped', 'table_exists', 'today_iso', 'update_row',
]
