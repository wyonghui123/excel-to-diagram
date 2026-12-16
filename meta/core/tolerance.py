# -*- coding: utf-8 -*-
"""容差内核 —— 百分比 / 绝对值、方向、供应商覆盖的唯一求值器（CAP-30）。

口径:
  ① 缺参数 / 取值非法一律按 0 —— 容差只能被显式配置放宽，缺省绝不放宽；
  ② `percent` 与 `absolute` 互斥：`basis` 显式参数 > 参数定义表 `tolerance_basis`；
     两者都未声明且有非零容差时抛 `ToleranceError`，不静默按 percent 解释绝对量；
  ③ 维度读取统一走 `core/parameter_reader.read_parameter`，不新增读取路径；
  ④ `bounds` 输出统一 `Decimal`，调用方不再自行换算；
  ⑤ 方向口径与既有实现一致：null / 未知一律按 `upper`（默认行为不变）；
  ⑥ 代码内写死的比较容差改由 `epsilon` 按量纲 + 精度派生，不按字面值复制。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Optional

from meta.core.coercion import as_decimal
from meta.core.parameter_reader import read_parameter
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

BASIS_PERCENT = 'percent'
BASIS_ABSOLUTE = 'absolute'
BASES = (BASIS_PERCENT, BASIS_ABSOLUTE)

DIRECTION_UPPER = 'upper'
DIRECTION_LOWER = 'lower'
DIRECTION_BOTH = 'both'
DIRECTIONS = (DIRECTION_UPPER, DIRECTION_LOWER, DIRECTION_BOTH)

DIMENSION_KEYS = ('org_id', 'document_type_id', 'line_type_id', 'item_group_id')

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')


class ToleranceError(ValueError):
    """容差参数定义非法（例如有非零取值却未声明基准）。"""

    def __init__(self, message: str, *, code: Optional[str] = None,
                 rule: str = 'TOLERANCE_DEFINITION_INVALID'):
        super().__init__(message)
        self.code = code
        self.rule = rule


@dataclass(frozen=True)
class Bounds:
    """容差上下界；不生效的一侧为 None。"""

    lower: Optional[Decimal]
    upper: Optional[Decimal]

    def contains(self, value: Any) -> bool:
        current = _to_decimal(value)
        if self.lower is not None and current < self.lower:
            return False
        if self.upper is not None and current > self.upper:
            return False
        return True


def _to_decimal(value: Any) -> Decimal:
    return as_decimal(value, _ZERO)


def _normalize_dims(dims: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = dims or {}
    return {key: source.get(key) or 0 for key in DIMENSION_KEYS}


class ToleranceResolver:
    """按参数 code + 维度求容差值 / 倍数 / 上下界。"""

    def __init__(self, ds: Any, *, dims: Optional[Dict[str, Any]] = None):
        self.ds = ds
        self.dims = _normalize_dims(dims)

    # ------------------------------------------------------------------ 定义表
    def definition(self, code: str) -> Dict[str, Any]:
        """参数定义行（`tolerance_basis` / `tolerance_direction`）；缺表按空处理。"""
        try:
            sql, params = apply_tenant_scope(
                'SELECT tolerance_basis, tolerance_direction '
                'FROM control_parameter_defs '
                "WHERE code = ? AND status = 'active'", [code],
                table='control_parameter_defs', data_source=self.ds)
            rows = self.ds.query(sql, params)
        except Exception as exc:  # noqa: BLE001 - 精简库 / 旧库无容差列
            logger.debug('[tolerance] 读取参数定义失败(%s)，按未声明处理: %s',
                         code, exc)
            return {}
        return rows[0] if rows else {}

    def basis(self, code: Optional[str]) -> Optional[str]:
        if not code:
            return None
        basis = str((self.definition(code) or {}).get('tolerance_basis') or '').lower()
        return basis if basis in BASES else None

    def direction(self, code: Optional[str]) -> str:
        if not code:
            return DIRECTION_UPPER
        direction = str(
            (self.definition(code) or {}).get('tolerance_direction') or '').lower()
        return direction if direction in DIRECTIONS else DIRECTION_UPPER

    # ------------------------------------------------------------------ 取值
    def value(self, code: str, *, dims: Optional[Dict[str, Any]] = None,
              default: Any = _ZERO) -> Decimal:
        """参数取值（Decimal）；缺定义 / 缺取值 / 非法值 → default（默认 0）。"""
        dimensions = _normalize_dims(dims) if dims is not None else self.dims
        raw = read_parameter(self.ds, code, None, dims=dimensions,
                             empty_as_default=False)
        if raw is None:
            return _to_decimal(default)
        return _to_decimal(raw)

    def ratio(self, code: str, *, dims: Optional[Dict[str, Any]] = None) -> Decimal:
        """百分数容差 → 倍数（5 → 0.05）。契约即百分比，absolute 声明按 0 处理。"""
        if self.basis(code) == BASIS_ABSOLUTE:
            logger.warning('[tolerance] %s 声明 absolute，不能作为倍数使用，按 0 处理',
                           code)
            return _ZERO
        return self.value(code, dims=dims) / _HUNDRED

    def bounds(self, code: Optional[str], base: Any, *,
               basis: Optional[str] = None,
               direction: Optional[str] = None,
               dims: Optional[Dict[str, Any]] = None,
               overrides: Any = None) -> Bounds:
        """容差上下界：percent → base×(1±tol%)；absolute → base±tol。

        Args:
            code: 参数 code；为 None 时必须给 `overrides`（无参数场景，如计划超量）。
            base: 基准量。
            basis / direction: 显式覆盖定义表声明。
            dims: 维度（只取 4 个标准维度键）。
            overrides: 已解析的容差值（供应商覆盖层 / 显式口径），优先于参数读取。
        """
        base_dec = _to_decimal(base)
        if overrides is not None:
            tolerance = _to_decimal(overrides)
        elif code:
            tolerance = self.value(code, dims=dims)
        else:
            tolerance = _ZERO

        resolved_direction = str(direction or self.direction(code)).lower()
        if resolved_direction not in DIRECTIONS:
            resolved_direction = DIRECTION_UPPER

        delta = _ZERO
        if tolerance != _ZERO:
            resolved_basis = str(basis or self.basis(code) or '').lower()
            if resolved_basis not in BASES:
                raise ToleranceError(
                    '容差参数 %s 有非零取值 %s，但未声明 tolerance_basis'
                    % (code, tolerance), code=code)
            if resolved_basis == BASIS_ABSOLUTE:
                delta = tolerance
            else:
                delta = base_dec * tolerance / _HUNDRED

        lower = (base_dec - delta
                 if resolved_direction in (DIRECTION_LOWER, DIRECTION_BOTH)
                 else None)
        upper = (base_dec + delta
                 if resolved_direction in (DIRECTION_UPPER, DIRECTION_BOTH)
                 else None)
        return Bounds(lower=lower, upper=upper)


# ---------------------------------------------------------------------------
# 量纲容差（纯函数）：替代各服务里写死的 1e-9 / 1e-6 / 0.005 / 0.01 常量
# ---------------------------------------------------------------------------
KIND_AMOUNT = 'amount'
KIND_QTY = 'qty'
KIND_RATIO = 'ratio'
KINDS = (KIND_AMOUNT, KIND_QTY, KIND_RATIO)

#: 数量档：十进制比较噪声，与业务精度无关
_QTY_EPSILON = Decimal('1e-9')
#: 比率档：百分比 / 比例比较档
_RATIO_EPSILON = Decimal('1e-6')


def epsilon(kind: str = KIND_AMOUNT, decimals: int = 2, *,
            half: bool = True) -> Decimal:
    """按「量纲 + 精度」派生比较容差；同量纲同精度必然同值。

    · `amount` + `half=True`  → 10^-decimals / 2（2 位 → 0.005，半档：舍入对称容差）
    · `amount` + `half=False` → 10^-decimals（2 位 → 0.01，整档：最小货币单位）
    · `qty`   → 1e-9（与 decimals 无关）
    · `ratio` → 1e-6（与 decimals 无关）
    """
    if kind == KIND_QTY:
        return _QTY_EPSILON
    if kind == KIND_RATIO:
        return _RATIO_EPSILON
    if kind != KIND_AMOUNT:
        raise ToleranceError(
            '未知容差量纲 %r（允许: %s）' % (kind, ', '.join(KINDS)),
            rule='TOLERANCE_KIND_INVALID')
    step = Decimal(1).scaleb(-int(decimals))
    return step / 2 if half else step


def is_close(left: Any, right: Any, kind: str = KIND_AMOUNT,
             decimals: int = 2, *, half: bool = True) -> bool:
    """`|left - right| <= epsilon(kind, decimals, half=half)`。

    空值 / 非法值按 0 处理（与模块内 `_to_decimal` 一致），不抛异常。
    """
    return abs(_to_decimal(left) - _to_decimal(right)) <= epsilon(
        kind, decimals, half=half)


__all__ = [
    'BASES',
    'BASIS_ABSOLUTE',
    'BASIS_PERCENT',
    'Bounds',
    'DIRECTIONS',
    'KIND_AMOUNT',
    'KIND_QTY',
    'KIND_RATIO',
    'KINDS',
    'ToleranceError',
    'ToleranceResolver',
    'epsilon',
    'is_close',
]