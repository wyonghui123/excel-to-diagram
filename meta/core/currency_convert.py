# -*- coding: utf-8 -*-
"""汇率换算（CurrencyConvert）—— 汇率查询与金额折算的唯一实现。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md CAP-19

口径：
  · `currency_rates.rate` 语义 = 1 单位 `from_currency` 折合 `rate` 单位
    `to_currency`，因此 `convert = amount × rate`；
  · 同币种直接返回原值（不查库、不舍入）；
  · 缺汇率 / 汇率非法 → `CurrencyRateMissing`（fail-closed，**不回落 1.0**）；
  · `ds` 由调用方显式传入（core 不持有全局数据源）；表缺失 / 查询异常按无汇率处理。
"""
import logging
from decimal import Decimal
from typing import Any, Optional

from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import normalize_decimals, round_amount
from meta.core.tenant_sql_guard import apply_tenant_scope

_ZERO = Decimal('0')
logger = logging.getLogger(__name__)

DEFAULT_RATE_TYPE = 'spot'


class CurrencyRateMissing(LookupError):
    """同币种对在指定日期无可用的有效汇率。"""

    def __init__(self, message: str = '', *, from_currency: Any = None,
                 to_currency: Any = None, rate_date: Any = None,
                 rate_type: str = DEFAULT_RATE_TYPE,
                 field_name: Optional[str] = None, rule: str = '',
                 code: str = '', details: Any = None):
        super().__init__(message or '缺少汇率: %s → %s @ %s' % (
            from_currency, to_currency, rate_date))
        self.from_currency = from_currency
        self.to_currency = to_currency
        self.rate_date = rate_date
        self.rate_type = rate_type
        self.field_name = field_name
        self.rule = rule
        self.code = code
        self.details = details


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ''


def _decimal(value: Any, field: str) -> Decimal:
    return as_decimal_or_raise(
        value, default=REQUIRE_VALUE,
        message='%s 不是合法数值: %r' % (field, value))


def _same_currency(left: Any, right: Any) -> bool:
    return str(left).strip().upper() == str(right).strip().upper()


def resolve_rate(ds, from_currency: Any, to_currency: Any, rate_date: Any, *,
                 rate_type: Optional[str] = None) -> Decimal:
    """查询「1 from_currency = rate to_currency」的有效汇率。

    Raises:
        CurrencyRateMissing: 币种缺失、汇率表不可用、无有效行或 rate <= 0。
    """
    kind = (rate_type or DEFAULT_RATE_TYPE)
    if _blank(from_currency) or _blank(to_currency):
        raise CurrencyRateMissing(
            '币种不能为空', from_currency=from_currency,
            to_currency=to_currency, rate_date=rate_date, rate_type=kind)
    if _same_currency(from_currency, to_currency):
        return Decimal('1')

    try:
        sql, params = apply_tenant_scope(
            'SELECT rate FROM currency_rates'
            ' WHERE currency_id = ? AND to_currency_id = ? AND rate_type = ?'
            ' AND valid_from <= ?'
            ' ORDER BY valid_from DESC, id DESC LIMIT 1',
            [from_currency, to_currency, kind, rate_date],
            'currency_rates', data_source=ds)
        rows = ds.query(sql, params)
    except Exception as error:  # noqa: BLE001 - 表缺失/连接异常按无汇率降级
        logger.warning('[currency_convert] 读取汇率失败 %s→%s: %s',
                       from_currency, to_currency, error)
        raise CurrencyRateMissing(
            '读取汇率失败: %s' % error, from_currency=from_currency,
            to_currency=to_currency, rate_date=rate_date,
            rate_type=kind) from error

    if not rows:
        raise CurrencyRateMissing(
            from_currency=from_currency, to_currency=to_currency,
            rate_date=rate_date, rate_type=kind)
    rate = as_decimal_or_raise(
        rows[0].get('rate'), default=REQUIRE_VALUE,
        error_cls=CurrencyRateMissing,
        message='汇率值非法: %r' % (rows[0].get('rate'),))
    if rate <= _ZERO:
        raise CurrencyRateMissing(
            '汇率必须大于 0: %r' % (rate,), from_currency=from_currency,
            to_currency=to_currency, rate_date=rate_date, rate_type=kind)
    return rate


def convert(amount: Any, *, from_currency: Any, to_currency: Any,
            rate_date: Any, ds, rounding: str = 'round',
            decimals: Any = 2,
            rate_type: Optional[str] = None) -> Decimal:
    """把 `amount` 从 `from_currency` 折算为 `to_currency`。

    同币种返回原值；跨币种按目标币种精度（`decimals`）与方向（`rounding`）舍入。
    """
    value = _decimal(amount, 'amount')
    if _same_currency(from_currency, to_currency):
        return value
    rate = resolve_rate(ds, from_currency, to_currency, rate_date,
                        rate_type=rate_type)
    return round_amount(value * rate, normalize_decimals(decimals), rounding)