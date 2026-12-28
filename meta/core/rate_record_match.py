# -*- coding: utf-8 -*-
"""费率记录匹配原语（CAP-09 / U-D1）
====================================

销售（`lookup_resolver` + `pricing_service`）、采购（`purchase_pricing_service`）、
委外（`subcontract_pricing_service`）三套取价**各有编排语义**，但底层反复出现
四个同形的小动作：

    in_window     有效期窗口过滤
    keys_match    声明式键值匹配（返回命中维度数）
    order_key     确定性排序键（priority / score / 有效期 / id）
    select_band   按数量区间过滤档位

本模块**只抽这四个原语**，不合并三套编排（对标 SAP 条件技术「一个匹配内核 +
多套来源编排」，见规范 §17.1/§17.2）。各编排的阶梯口径（销售 `scale` vs 采购
`qty_from/qty_to`）继续由调用方决定，本模块不介入。

[区间开闭必须由调用方声明]
    - 销售定价 SQL：`valid_to > 定价日`（**不含上界**）
    - 采购取价：`valid_to <= 定价日` 剔除（**不含上界**）
    - 委外加工费：`valid_to < 加工日` 才剔除（**含上界**）
    故 `in_window` / `select_band` 都提供 `upper_inclusive` 开关，禁止一刀切。
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Tuple
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise

_EMPTY_VALUES = (None, "", 0, "0")
_DECIMAL_ZERO = Decimal("0")
_DECIMAL_INF = Decimal("Infinity")


class ScaleConfigError(ValueError):
    """阶梯配置错误（from/to 缺失/非数值/区间非法/重叠）。

    与 `lookup_resolver.ResolutionError`、`calc_procedure_executor.CalculationError`
    并列：共享原语只抛本异常，由两个调用方各自包装成领域错误。
    """


def _decimal_or_none(value: Any) -> Optional[Decimal]:
    """容错解析为有限 Decimal；空值/非法/非有限/bool -> None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec.is_finite() else None


def _strict_decimal(value: Any, *, record_id: Any, index: int,
                    label: str = "from/to") -> Decimal:
    """严格解析（委托 `as_decimal_or_raise`）；空值/非法/非有限抛 ScaleConfigError。"""
    message = (f"费率记录 {record_id} 的第 {index + 1} 档 "
               f"{label} 非数值：{value!r}")
    try:
        dec = as_decimal_or_raise(value, default=REQUIRE_VALUE,
                                  message=message)
    except ValueError as exc:
        raise ScaleConfigError(message) from exc
    if not dec.is_finite():
        raise ScaleConfigError(message)
    return dec


def _fmt_num(value: Decimal) -> str:
    """兼容旧文案的数值格式（float 形态：10 -> 10.0 / 无穷 -> inf）。"""
    try:
        return str(float(value))
    except (OverflowError, ValueError):
        return str(value)


def _scale_spans(scale: List[Dict[str, Any]],
                 record_id: Any) -> List[Tuple[Decimal, Decimal, int]]:
    """解析并校验档位区间；返回声明顺序的 (from, to, 1-based index)。"""
    spans: List[Tuple[Decimal, Decimal, int]] = []
    for index, tier in enumerate(scale):
        lo = tier.get("from")
        hi = tier.get("to")
        if lo in (None, ""):
            raise ScaleConfigError(
                f"费率记录 {record_id} 的第 {index + 1} 档缺少 from")
        lo_d = _strict_decimal(lo, record_id=record_id, index=index)
        hi_d = (_DECIMAL_INF if hi in (None, "")
                else _strict_decimal(hi, record_id=record_id, index=index))
        if lo_d >= hi_d:
            raise ScaleConfigError(
                f"费率记录 {record_id} 的第 {index + 1} 档区间非法："
                f"from={_fmt_num(lo_d)} 必须小于 to={_fmt_num(hi_d)}")
        spans.append((lo_d, hi_d, index + 1))
    ordered = sorted(spans, key=lambda item: (item[0], item[1], item[2]))
    for prev, cur in zip(ordered, ordered[1:]):
        if cur[0] < prev[1]:
            raise ScaleConfigError(
                f"费率记录 {record_id} 的阶梯区间重叠："
                f"第 {prev[2]} 档 [{_fmt_num(prev[0])}, {_fmt_num(prev[1])}) 与 "
                f"第 {cur[2]} 档 [{_fmt_num(cur[0])}, {_fmt_num(cur[1])}) 相交")
    return spans


def validate_scale_intervals(scale: List[Dict[str, Any]],
                             record_id: Any = None) -> None:
    """档位区间必须 from < to 且互不重叠；**允许留空档**（Decimal 校验）。"""
    _scale_spans(scale or [], record_id)


def evaluate_scale_tiers(
    tiers: List[Dict[str, Any]],
    qty: Any,
    semantic: str = "total",
    *,
    record_id: Any = None,
    raise_on_gap: bool = True,
) -> Dict[str, Any]:
    """共享阶梯原语：`total` / `incremental`，返回 Decimal 费率/金额/分段明细。

    区间语义固定 `[from, to)`，`to` 空/None = +inf；`qty <= 0` 返回费率 0/金额 0。
    `total` 未命中时 `raise_on_gap=True` 抛 `ScaleConfigError`（`_op_tier` 传
    False 保持旧静默 0 行为）。本函数只算「毛费率」（不做 `rate_qty` 折算）。
    """
    qty_d = _decimal_or_none(qty)
    if qty_d is None:
        qty_d = _DECIMAL_ZERO
    if not tiers:
        return {"semantic": semantic, "qty": qty_d, "rate": _DECIMAL_ZERO,
                "amount": _DECIMAL_ZERO, "tier": None, "segments": []}
    spans = _scale_spans(tiers, record_id)
    if qty_d <= 0:
        return {"semantic": semantic, "qty": qty_d, "rate": _DECIMAL_ZERO,
                "amount": _DECIMAL_ZERO, "tier": None, "segments": []}

    def _tier_rate(tier: Dict[str, Any]) -> Decimal:
        dec = _decimal_or_none(tier.get("rate"))
        return _DECIMAL_ZERO if dec is None else dec

    tier_by_index = {idx: tiers[idx - 1] for _lo, _hi, idx in spans}
    if semantic == "incremental":
        total = _DECIMAL_ZERO
        segments: List[Dict[str, Any]] = []
        for lo, hi, idx in spans:
            seg = min(qty_d, hi) - lo
            if seg <= 0:
                continue
            rate = _tier_rate(tier_by_index[idx])
            seg_amount = seg * rate
            total += seg_amount
            segments.append({
                "from": lo,
                "to": None if hi.is_infinite() else hi,
                "qty": seg, "rate": rate, "amount": seg_amount,
            })
        return {"semantic": semantic, "qty": qty_d,
                "rate": total / qty_d, "amount": total,
                "tier": None, "segments": segments}

    if semantic != "total":
        raise ScaleConfigError(
            f"未知的阶梯语义：{semantic!r}（可选 ['incremental', 'total']）")

    for lo, hi, idx in spans:
        if lo <= qty_d < hi:
            rate = _tier_rate(tier_by_index[idx])
            return {
                "semantic": semantic,
                "qty": qty_d,
                "rate": rate,
                "amount": rate * qty_d,
                "tier": {"from": lo,
                         "to": None if hi.is_infinite() else hi,
                         "rate": rate},
                "segments": [],
            }
    if raise_on_gap:
        declared = ", ".join(
            f"[{_fmt_num(lo)}, {_fmt_num(hi)})" for lo, hi, _ in spans)
        raise ScaleConfigError(
            f"数量 {_fmt_num(qty_d)} 不落在费率记录 {record_id} 的"
            f"任何阶梯档位内（已声明 {declared}）")
    return {"semantic": semantic, "qty": qty_d, "rate": _DECIMAL_ZERO,
            "amount": _DECIMAL_ZERO, "tier": None, "segments": []}


def is_blank(value: Any) -> bool:
    """键值是否视为「未声明」（None / 空串 / 0 / '0'）。"""
    return value in _EMPTY_VALUES


def _date_key(value: Any) -> Optional[str]:
    """把日期归一成 ``YYYY-MM-DD``；空值/不可解析返回 None。"""
    if value in (None, ""):
        return None
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    return text[:10] if text else None


def _date_ordinal(value: Any) -> int:
    """日期转整数序数，供排序使用；不可解析返回 0。"""
    key = _date_key(value)
    if not key:
        return 0
    try:
        return date.fromisoformat(key).toordinal()
    except ValueError:
        return 0


def in_window(record: Dict[str, Any], on_date: Any,
              *, end_inclusive: bool = False) -> bool:
    """记录的有效期是否覆盖 ``on_date``。

    Args:
        record: 含 ``valid_from`` / ``valid_to`` 的记录（缺失视为不限制）。
        on_date: 业务日期；为空时**不做有效期过滤**（返回 True）。
        end_inclusive: 上界是否含当日。销售/采购为 ``False``，委外为 ``True``。
    """
    day = _date_key(on_date)
    if not day:
        return True
    start = _date_key(record.get("valid_from"))
    end = _date_key(record.get("valid_to"))
    if start and start > day:
        return False
    if end:
        if end_inclusive:
            if end < day:
                return False
        elif end <= day:
            return False
    return True


def keys_match(
    keys: Dict[str, Any],
    dims: Dict[str, Any],
    *,
    skip_blank: bool = False,
    compare: Optional[Dict[str, Callable[[Any, Any], bool]]] = None,
) -> Optional[int]:
    """按 ``dims`` 逐维度比对候选 ``keys``，返回命中维度数。

    Returns:
        命中维度数（0 表示没有需要匹配的维度）；任一已声明维度不符返回 ``None``。

    Args:
        keys: 候选记录声明的键值（``rate_records.keys`` 已反序列化）。
        dims: 本次要匹配的维度与取值。
        skip_blank: ``True`` 时跳过取值属于 ``None/''/0/'0'`` 的维度
            （委外「未声明即不约束」口径）；``False`` 时所有维度都必须命中
            （销售槽位口径）。
        compare: 按维度的自定义比较器；缺省用 ``==``（委外需整数/字符串口径）。
    """
    score = 0
    for field, wanted in dims.items():
        if skip_blank and is_blank(wanted):
            continue
        if field not in keys:
            return None
        actual = keys[field]
        comparator = (compare or {}).get(field)
        if comparator is not None:
            if not comparator(actual, wanted):
                return None
        elif actual != wanted:
            return None
        score += 1
    return score


def order_key(
    priority: Any = 100,
    record_id: Any = 0,
    valid_from: Any = None,
    *,
    score: Optional[int] = None,
    id_desc: bool = False,
) -> Tuple[Any, ...]:
    """确定性排序键（**越小越优先**）。

    维度顺序（存在的才参与）：
        -score（高命中优先）→ priority（小优先）→ -valid_from（起始日近优先）
        → id（默认升序，``id_desc=True`` 时降序）

    ``valid_from`` 仅作 tie-break 预留（对标用友「多行同时有效时按起始日最近
    优先」），不传时排序结果与改造前完全一致。
    """
    key: List[Any] = []
    if score is not None:
        key.append(-int(score))
    priority_d = _decimal_or_none(priority)
    key.append(Decimal("100") if priority_d is None else priority_d)
    if valid_from is not None:
        key.append(-_date_ordinal(valid_from))
    rid = int(record_id or 0)
    key.append(-rid if id_desc else rid)
    return tuple(key)


def select_band(
    records: List[Dict[str, Any]],
    qty: Any,
    *,
    lower_key: str = "qty_from",
    upper_key: str = "qty_to",
    upper_inclusive: bool = True,
) -> List[Dict[str, Any]]:
    """筛出覆盖 ``qty`` 的档位记录（保持入参顺序）。

    Args:
        records: 档位记录列表。
        qty: 本次数量；非数值时返回空列表（调用方走平铺价回落）。
        lower_key / upper_key: 区间字段名（销售阶梯用 ``from`` / ``to``）。
        upper_inclusive: 上界含端点。采购/销售为 ``True``，销售 ``scale`` 为
            ``False``（含下不含上）。
    """
    value = _decimal_or_none(qty)
    if value is None:
        return []
    matched: List[Dict[str, Any]] = []
    for record in records:
        lower = _decimal_or_none(record.get(lower_key))
        upper = _decimal_or_none(record.get(upper_key))
        if lower is not None and value < lower:
            continue
        if upper is not None:
            if upper_inclusive:
                if value > upper:
                    continue
            elif value >= upper:
                continue
        matched.append(record)
    return matched