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
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import normalize_decimals, round_amount
from meta.core.tenant_sql_guard import apply_tenant_scope

_ZERO = Decimal('0')
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def default_rate_type() -> str:
    """[B1-0d 2026-12-23] 默认汇率类型从 currency_rate schema 的 rate_type 默认值派生。"""
    import yaml
    path = Path(__file__).resolve().parents[1] / 'schemas' / 'currency_rate.yaml'
    with open(path, encoding='utf-8') as fh:
        data = yaml.safe_load(fh) or {}
    for field in data.get('fields') or []:
        if isinstance(field, dict) and field.get('id') == 'rate_type':
            default = field.get('default')
            if isinstance(default, str) and default.strip():
                return default.strip()
    raise ValueError('currency_rate.rate_type schema 未声明默认值（B1-0d 要求）')


DEFAULT_RATE_TYPE = default_rate_type()
DEFAULT_RATE_TYPES = (DEFAULT_RATE_TYPE,)

#: 反向汇率量化位数（1/rate，HALF_UP）——单一事实常量（WP3/FR-012）
INVERSE_RATE_SCALE = 10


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


def _assert_temporal_semantics() -> None:
    """[B1-0c 2026-12-23] 解析器断言：currency_rate 必须声明 as_of_latest。"""
    from meta.core.masterdata_registry import temporal_semantics_of
    if temporal_semantics_of('currency_rate') != 'as_of_latest':
        raise ValueError(
            'currency_rate.temporal_semantics 必须为 as_of_latest，'
            '当前=%r（不再静默按错误语义取数）'
            % (temporal_semantics_of('currency_rate'),))


def _query_rate_row(ds, currency_id: Any, to_currency_id: Any,
                    rate_type: str, on_date: str, *, tenant_id: Optional[int]):
    """单次查库（已租户化）：ORDER BY valid_from DESC, id DESC LIMIT 1。"""
    sql, params = apply_tenant_scope(
        'SELECT id, rate, rate_type, valid_from FROM currency_rates'
        ' WHERE currency_id = ? AND to_currency_id = ? AND rate_type = ?'
        ' AND valid_from <= ?'
        ' ORDER BY valid_from DESC, id DESC LIMIT 1',
        [currency_id, to_currency_id, rate_type, on_date],
        'currency_rates', tenant_id=tenant_id, data_source=ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def resolve_rate_detail(
    ds, from_currency_id: Any, to_currency_id: Any, rate_date: Any = None, *,
    rate_types: Optional[Any] = None, tenant_id: Optional[int] = None,
    allow_inverse: bool = True,
) -> Optional[dict]:
    """[B1-1 2026-12-23] 汇率取数唯一实现（currency_rates 单一事实裁定）。

    - ``rate_types`` 有序回退链，缺省 = :data:`DEFAULT_RATE_TYPES`（schema 派生）；
    - 每个 type 先查 direct，未命中且 ``allow_inverse`` 再查 reverse，命中即返回；
    - 返回 ``{'rate', 'rate_type', 'valid_from', 'row_id', 'direction'}``；
      ``direction`` ∈ ``same | direct | inverse``；
    - 仅「查无记录」返回 ``None``；数据库 / 租户异常原样上抛。
    """
    from datetime import date as _date

    _assert_temporal_semantics()

    chain = tuple(rate_types) if rate_types else DEFAULT_RATE_TYPES
    if not chain:
        chain = DEFAULT_RATE_TYPES
    on_date = str(rate_date)[:10] if rate_date else _date.today().isoformat()

    if _blank(from_currency_id) or _blank(to_currency_id):
        return None
    if _same_currency(from_currency_id, to_currency_id):
        return {
            'rate': Decimal('1'),
            'rate_type': chain[0],
            'valid_from': on_date,
            'row_id': None,
            'direction': 'same',
        }

    for rate_type in chain:
        row = _query_rate_row(ds, from_currency_id, to_currency_id,
                              rate_type, on_date, tenant_id=tenant_id)
        direction = 'direct'
        if row is None and allow_inverse:
            row = _query_rate_row(ds, to_currency_id, from_currency_id,
                                  rate_type, on_date, tenant_id=tenant_id)
            direction = 'inverse'
        if row is None:
            continue
        raw = row.get('rate')
        if raw in (None, ''):
            continue
        try:
            rate = Decimal(str(raw))
        except Exception:  # noqa: BLE001 - 非法行按无有效记录跳过
            continue
        if rate <= _ZERO:
            continue
        raw_rate = rate
        if direction == 'inverse':
            rate = (Decimal(1) / rate).quantize(
                Decimal(1).scaleb(-INVERSE_RATE_SCALE),
                rounding=ROUND_HALF_UP)
        detail = {
            'rate': rate,
            'rate_type': str(row.get('rate_type') or rate_type),
            'valid_from': str(row.get('valid_from') or '')[:10],
            'row_id': row.get('id'),
            'direction': direction,
        }
        if direction == 'inverse':
            detail['raw_rate'] = raw_rate
            detail['quantized_scale'] = INVERSE_RATE_SCALE
        return detail
    return None


def resolve_currency_meta(
    ds, code_or_id: Any, *, tenant_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """[WP3/FR-012] 按 id 或 code 解析币种元数据（唯一入口）。

    返回 ``{'id', 'code', 'decimal_places'}``；查无返回 ``None``；
    数据库 / 租户异常原样上抛，由调用方决定如何降级。
    """
    if _blank(code_or_id):
        return None
    text = str(code_or_id).strip()
    if isinstance(code_or_id, int) or (text.isdigit() and int(text) > 0):
        sql, params = apply_tenant_scope(
            'SELECT id, code, decimal_places FROM currencies'
            ' WHERE id = ? LIMIT 1',
            [int(text)], 'currencies', tenant_id=tenant_id, data_source=ds)
    else:
        sql, params = apply_tenant_scope(
            'SELECT id, code, decimal_places FROM currencies'
            ' WHERE code = ? LIMIT 1',
            [text.upper()], 'currencies', tenant_id=tenant_id, data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        return None
    row = rows[0]
    raw_places = row.get('decimal_places')
    try:
        decimals = int(raw_places) if raw_places not in (None, '') else 2
    except (TypeError, ValueError):
        decimals = 2
    if decimals < 0:
        decimals = 0
    return {
        'id': row.get('id'),
        'code': str(row.get('code') or text).strip().upper(),
        'decimal_places': decimals,
    }


def resolve_rate(ds, from_currency: Any, to_currency: Any, rate_date: Any, *,
                 rate_type: Optional[str] = None) -> Decimal:
    """查询「1 from_currency = rate to_currency」的有效汇率（兼容包装）。

    行为与原实现一致：默认链 + ``allow_inverse=False``；异常统一抛
    ``CurrencyRateMissing``。

    Raises:
        CurrencyRateMissing: 币种缺失、汇率表不可用、无有效行或 rate <= 0。
    """
    kind = (rate_type or default_rate_type())
    if _blank(from_currency) or _blank(to_currency):
        raise CurrencyRateMissing(
            '币种不能为空', from_currency=from_currency,
            to_currency=to_currency, rate_date=rate_date, rate_type=kind)
    if _same_currency(from_currency, to_currency):
        return Decimal('1')

    chain = (rate_type,) if rate_type else None
    try:
        detail = resolve_rate_detail(
            ds, from_currency, to_currency, rate_date,
            rate_types=chain, allow_inverse=False)
    except Exception as error:  # noqa: BLE001 - 表缺失/连接异常按无汇率降级
        logger.warning('[currency_convert] 读取汇率失败 %s→%s: %s',
                       from_currency, to_currency, error)
        raise CurrencyRateMissing(
            '读取汇率失败: %s' % error, from_currency=from_currency,
            to_currency=to_currency, rate_date=rate_date,
            rate_type=kind) from error

    if detail is None:
        raise CurrencyRateMissing(
            from_currency=from_currency, to_currency=to_currency,
            rate_date=rate_date, rate_type=kind)
    return detail['rate']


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