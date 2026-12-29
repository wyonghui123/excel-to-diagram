# -*- coding: utf-8 -*-
"""金额类型与边界转换 —— 定价/金额层唯一入口（Spec FR-001 / §4.2.1）。

职责:
  · 严格 Decimal 解析薄包装（委托 `guard_support.as_decimal_or_raise`，
    `AmountError` 定义在 `amount_kernel.py`，不复制解析逻辑）；
  · 存储边界 / API 边界 / trace 字符串三类显式转换；
  · 金额上下文 `MoneyContext`；
  · 兼容开关集中解析 `resolve_amount_flags`（唯一 `os.getenv` 读取点）。

约束:
  · L0 纯原语：不 import `meta.services`、不出现业务对象表名；
  · `coercion.py` 保持宽容层，不新增严格接口；
  · 禁止在各模块自行 `os.getenv` 或新增本地布尔 helper。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

from meta.core.coercion import as_bool, is_blank
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    MAX_AMOUNT_DECIMALS,
    canonical_mode,
    normalize_decimals,
)

logger = logging.getLogger(__name__)

#: 税额聚合层级取值域（Spec §8 / FR-049）
TAX_ROUNDING_LEVELS = ('line', 'tax_group', 'document')
#: 汇率日期策略取值域（Spec §8 / FR-049）
RATE_DATE_POLICIES = ('document_date', 'posting_date', 'fixed_date')

#: 后端 → 是否有损（SQLite REAL 存 float，PG NUMERIC 保留 Decimal）。
#: 用字典查表避免散落的后端字面量分支（check_db_ssot R3）。
_STORAGE_BACKENDS = {
    'sqlite': True,
    'sqlite3': True,
    'pg': False,
    'postgres': False,
    'postgresql': False,
}


def parse_decimal(value: Any, *, field: str, allow_none: bool = False):
    """严格解析为有限 Decimal；非法/非有限抛 `AmountError`。

    委托 `guard_support.as_decimal_or_raise`（严格解析 SSOT）；
    `allow_none=True` 时空值返回 None。
    """
    from meta.core.amount_kernel import AmountError

    if allow_none and is_blank(value):
        return None
    dec = as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=AmountError,
        message='无法解析为数值: %r' % (value,),
        field_name=field, rule='AMOUNT_NOT_NUMERIC',
        details={'field': field, 'value': repr(value),
                 'source_type': type(value).__name__})
    if not dec.is_finite():
        raise AmountError(
            '无法解析为有限数值: %r' % (value,),
            rule='AMOUNT_NOT_NUMERIC', field_name=field,
            details={'field': field, 'value': repr(value),
                     'source_type': type(value).__name__})
    return dec


def to_storage_number(value: Any, *, backend: str = 'sqlite',
                      trace: Optional[Dict[str, Any]] = None) -> Any:
    """唯一允许的存储边界转换。

    SQLite `REAL` 返回 `float` 并在 `trace` 标记 `storage_lossy=true`；
    PG/NUMERIC 返回 `Decimal`。未知后端显式失败。
    """
    if value is None:
        return None
    dec = parse_decimal(value, field='storage')
    key = str(backend or 'sqlite').strip().lower()
    lossy = _STORAGE_BACKENDS.get(key)
    if lossy is None:
        raise ValueError('未知存储后端: %r' % (backend,))
    if lossy:
        if isinstance(trace, dict):
            trace['storage_lossy'] = True
        return float(dec)
    return dec


def to_api_number(value: Any) -> Optional[float]:
    """既有 API 数值字段兼容输出（不再额外舍入）。"""
    if value is None:
        return None
    dec = parse_decimal(value, field='api')
    return float(dec)


def to_trace_string(value: Any) -> Optional[str]:
    """trace / 审计十进制字符串（不使用科学计数法，保留实际 scale）。"""
    if value is None:
        return None
    dec = parse_decimal(value, field='trace')
    return format(dec, 'f')


@dataclass(frozen=True)
class MoneyContext:
    """金额上下文：币种 + 精度 + 舍入方向（避免函数间散传裸精度）。"""

    currency_id: Any = None
    currency_code: str = ''
    decimals: int = DEFAULT_AMOUNT_DECIMALS
    rounding: str = 'half_up'
    source: str = 'default'

    def __post_init__(self):
        code = '' if self.currency_code is None else str(self.currency_code).strip()
        object.__setattr__(self, 'currency_code', code)
        object.__setattr__(self, 'decimals', normalize_decimals(self.decimals))
        mode = canonical_mode(self.rounding, strict=False, default=None) or 'half_up'
        object.__setattr__(self, 'rounding', mode)


@dataclass(frozen=True)
class AmountFlags:
    """金额/定价兼容开关快照（不可变）。"""

    rounding_strict: bool = False
    inclusive_tax_first: bool = False
    dual_run: bool = False
    price_scale_default: Optional[int] = None
    tax_rounding_level: str = 'line'
    rate_date_policy: str = 'document_date'

    def as_dict(self) -> Dict[str, Any]:
        return {
            'rounding_strict': self.rounding_strict,
            'inclusive_tax_first': self.inclusive_tax_first,
            'dual_run': self.dual_run,
            'price_scale_default': self.price_scale_default,
            'tax_rounding_level': self.tax_rounding_level,
            'rate_date_policy': self.rate_date_policy,
        }


#: 开关定义表：字段名 -> (env 名, 控制参数 code)
_FLAG_SPECS = (
    ('rounding_strict', 'AMOUNT_ROUNDING_STRICT', 'amount_rounding_strict'),
    ('inclusive_tax_first', 'AMOUNT_INCLUSIVE_TAX_FIRST',
     'amount_inclusive_tax_first'),
    ('dual_run', 'AMOUNT_DUAL_RUN', 'amount_dual_run'),
    ('price_scale_default', 'PRICE_SCALE_DEFAULT', 'price_scale_default'),
    ('tax_rounding_level', 'AMOUNT_TAX_ROUNDING_LEVEL', 'tax_rounding_level'),
    ('rate_date_policy', 'AMOUNT_RATE_DATE_POLICY', 'rate_date_policy'),
)


def _db_explain(resolver, code: str, dims: Mapping[str, Any]
                ) -> Optional[Dict[str, Any]]:
    """读取单个控制参数的命中链；异常 WARNING 后视为未配置。"""
    try:
        return resolver.explain(code, dict(dims))
    except Exception as exc:  # noqa: BLE001 - 配置不可用不得打断业务流转
        logger.warning('[amount_flags] 控制参数 %s 读取失败，忽略 DB 层: %s',
                       code, exc)
        return None


def _resolve_raw_flag(field: str, env_name: str, code: str, *,
                      env: Mapping[str, str],
                      resolver: Any,
                      dims: Mapping[str, Any],
                      overrides: Mapping[str, Any]) -> Any:
    """按 §4.2.13 C 优先级取原始值：override > value > env > def default。"""
    if field in overrides:
        candidate = overrides.get(field)
        if not is_blank(candidate):
            return candidate

    def_default = None
    if resolver is not None:
        payload = _db_explain(resolver, code, dims)
        if payload:
            source = payload.get('source') or {}
            source_type = source.get('type')
            value = payload.get('value')
            if source_type == 'value':
                if not is_blank(value):
                    return value
            elif source_type == 'default':
                def_default = value

    env_value = env.get(env_name)
    if not is_blank(env_value):
        return env_value

    if not is_blank(def_default):
        return def_default
    return None


def _resolve_enum(raw: Any, *, field: str, allowed, default: str,
                  rule: str, strict: bool) -> str:
    from meta.core.amount_kernel import AmountError

    if raw is None:
        return default
    text = str(raw).strip().lower()
    if not text:
        return default
    if text in allowed:
        return text
    if strict:
        raise AmountError(
            '%s 非法值: %r（允许 %s）' % (field, raw, '/'.join(allowed)),
            rule=rule, field_name=field,
            details={'field': field, 'value': raw, 'allowed': list(allowed)})
    logger.warning('[amount_flags] %s 非法值 %r，回落默认 %s',
                   field, raw, default)
    return default


def _resolve_price_scale(raw: Any, *, strict: bool) -> Optional[int]:
    from meta.core.amount_kernel import AmountError

    if is_blank(raw):
        return None
    try:
        dec = Decimal(str(raw).strip())
    except Exception:  # noqa: BLE001 - 统一走下方非法值策略
        dec = None
    valid = (
        dec is not None and dec.is_finite()
        and dec == dec.to_integral_value()
        and 0 <= int(dec) <= MAX_AMOUNT_DECIMALS
    )
    if valid:
        return int(dec)
    if strict:
        raise AmountError(
            'PRICE_SCALE_DEFAULT 非法值: %r（允许 0~%d 的整数）'
            % (raw, MAX_AMOUNT_DECIMALS),
            rule='AMOUNT_PRICE_SCALE_INVALID', field_name='price_scale_default',
            details={'field': 'price_scale_default', 'value': raw})
    logger.warning('[amount_flags] PRICE_SCALE_DEFAULT 非法值 %r，回落 None', raw)
    return None


def resolve_amount_flags(data_source: Any = None, *,
                         dims: Optional[Mapping[str, Any]] = None,
                         strict: bool = True,
                         overrides: Optional[Mapping[str, Any]] = None
                         ) -> AmountFlags:
    """集中解析金额兼容开关（唯一环境变量读取点）。

    优先级（§4.2.13 C）:
      显式 overrides > DB `control_parameter_value` > 环境变量 >
      DB `control_parameter_def.default_value` > 代码默认。

    布尔项走 `coercion.as_bool`；枚举项显式校验（严格模式抛 `AmountError`，
    非严格模式 WARNING 回落代码默认）；`data_source=None` 时跳过 DB 层。
    """
    env = os.environ
    dims_map: Dict[str, Any] = dict(dims or {})
    overrides_map: Dict[str, Any] = dict(overrides or {})

    resolver = None
    if data_source is not None:
        try:
            from meta.core.control_parameter_service import ControlParameterResolver
            from meta.core.parameter_reader import parameter_data_source
            resolver = ControlParameterResolver(
                parameter_data_source(data_source))
        except Exception as exc:  # noqa: BLE001 - 配置不可用不得打断业务流转
            logger.warning('[amount_flags] 控制参数解析器初始化失败: %s', exc)
            resolver = None

    raw_by_field: Dict[str, Any] = {}
    for field, env_name, code in _FLAG_SPECS:
        raw_by_field[field] = _resolve_raw_flag(
            field, env_name, code, env=env, resolver=resolver,
            dims=dims_map, overrides=overrides_map)

    return AmountFlags(
        rounding_strict=as_bool(raw_by_field['rounding_strict']),
        inclusive_tax_first=as_bool(raw_by_field['inclusive_tax_first']),
        dual_run=as_bool(raw_by_field['dual_run']),
        price_scale_default=_resolve_price_scale(
            raw_by_field['price_scale_default'], strict=strict),
        tax_rounding_level=_resolve_enum(
            raw_by_field['tax_rounding_level'], field='tax_rounding_level',
            allowed=TAX_ROUNDING_LEVELS, default='line',
            rule='AMOUNT_TAX_ROUNDING_LEVEL_INVALID', strict=strict),
        rate_date_policy=_resolve_enum(
            raw_by_field['rate_date_policy'], field='rate_date_policy',
            allowed=RATE_DATE_POLICIES, default='document_date',
            rule='AMOUNT_RATE_DATE_POLICY_INVALID', strict=strict),
    )


__all__ = [
    'AmountFlags', 'MoneyContext',
    'TAX_ROUNDING_LEVELS', 'RATE_DATE_POLICIES',
    'parse_decimal', 'to_storage_number', 'to_api_number', 'to_trace_string',
    'resolve_amount_flags',
]
